"""Capture → clarify → review → post workflow for drafts.

One capture (a typed note, a voice clip, a receipt photo) is stored as a `source` and may
produce several drafts, one per transaction found in it. Nothing reaches the ledger until a
person approves a draft; flags marked `block` need an explicit yes on top of that.
"""
import logging
from datetime import date
from decimal import Decimal
from difflib import SequenceMatcher
from statistics import median

import psycopg
from psycopg.types.json import Jsonb

from . import ai, clock, issues, ledger, reports, rules, storage
from .ai import extract
from .ledger import Entry, LedgerError, Line, NeedsAction
from .log import event, short
from .numbers import find_amounts, main_amount, nfc, prep
from .vouchers import INCOMING, MONEY_METHODS, Flag, ParsedDraft, bn_money, complete, sides

CUSTOMER_TYPES = {"sale", "receipt", "other_income", "sales_return"}
AMOUNT_FIELDS = ("amount", "discount", "vat", "interest", "fee")
EDITABLE = {"transaction_type", "amount", "entry_date", "payment_method", "payments", "transfer_to", "party",
            "expense_category", "discount", "vat", "interest", "fee"}
# Flags decided once at capture (they describe the input, not the books); the rest are recomputed on every save.
STATIC_FLAGS = {"same_evidence", "multiple_amounts", "parsers_disagree"}
UNUSUAL_FACTOR, UNUSUAL_MIN_HISTORY = 10, 5
SIMILAR_NAME = 0.75


class CaptureError(LedgerError):
    """The capture could not be turned into drafts (no speech recognised, no AI provider for a photo...)."""


def known_parties(conn, org_id) -> list[str]:
    return [r["name"] for r in conn.execute("SELECT name FROM parties WHERE organization_id = %s", (org_id,))]


# --- Flags: things a person must confirm or look at before posting -------------------------

def _flag_duplicate(conn, org_id, d: ParsedDraft, draft_id) -> Flag | None:
    if d.amount is None or d.transaction_type == "unknown":
        return None
    rows = conn.execute(
        """SELECT d.id, d.status, d.source_text, e.number FROM drafts d
             LEFT JOIN journal_entries e ON e.source_draft_id = d.id
            WHERE d.organization_id = %s AND d.status <> 'rejected' AND d.id IS DISTINCT FROM %s
              AND d.parsed->>'transaction_type' = %s AND (d.parsed->>'amount')::numeric = %s
              AND d.parsed->>'entry_date' = %s
              AND lower(COALESCE(d.parsed->>'party', '')) = lower(%s)
              AND NOT EXISTS (SELECT 1 FROM journal_entries r WHERE r.reverses_id = e.id)
            ORDER BY d.created_at LIMIT 5""",
        (org_id, draft_id, d.transaction_type, d.amount, d.entry_date.isoformat(), d.party or "")).fetchall()
    if not rows:
        return None
    return Flag(code="likely_duplicate", level="block",
                message="একই দিনে একই পরিমাণের একই লেনদেন আগেই আছে — ডুপ্লিকেট কিনা দেখুন",
                detail={"matches": [{"draft_id": str(r["id"]), "status": r["status"], "entry_number": r["number"],
                                     "text": short(r["source_text"], 80)} for r in rows]})


def _flag_unusual(conn, org_id, d: ParsedDraft) -> Flag | None:
    if d.amount is None or d.transaction_type == "unknown":
        return None
    history = [r["a"] for r in conn.execute(
        """SELECT (parsed->>'amount')::numeric AS a FROM drafts
            WHERE organization_id = %s AND status = 'posted' AND parsed->>'transaction_type' = %s""",
        (org_id, d.transaction_type))]
    if len(history) < UNUSUAL_MIN_HISTORY:
        return None
    usual = median(history)
    if usual <= 0 or d.amount <= usual * UNUSUAL_FACTOR:
        return None
    return Flag(code="unusual_amount", level="block",
                message=f"{bn_money(d.amount)} এই ধরনের লেনদেনের স্বাভাবিক পরিমাণের ({bn_money(usual)}) চেয়ে অনেক বেশি — ঠিক আছে তো?",
                detail={"usual": str(usual), "history": len(history)})


def _flag_similar_party(conn, org_id, d: ParsedDraft) -> Flag | None:
    if not d.party:
        return None
    name = nfc(d.party.lower()).strip()
    names = known_parties(conn, org_id)
    if any(nfc(n.lower()) == name for n in names):
        return None
    close = [n for n in names if SequenceMatcher(None, name, nfc(n.lower())).ratio() >= SIMILAR_NAME]
    if not close:
        return None
    return Flag(code="similar_party", level="block",
                message=f"“{d.party}” নতুন নাম, কিন্তু “{close[0]}” নামে একজন আছে — একই ব্যক্তি হলে নাম ঠিক করুন",
                detail={"existing": close[:3]})


def _flag_overpaid(conn, org_id, d: ParsedDraft) -> Flag | None:
    if d.transaction_type not in ("receipt", "payment") or not d.party or d.amount is None:
        return None
    column = "receivable" if d.transaction_type == "receipt" else "payable"
    owed = next((p[column] for p in reports.party_balances(conn, org_id)
                 if nfc(p["name"].lower()) == nfc(d.party.lower())), Decimal(0))
    settled = d.amount + (d.discount or 0)
    if settled <= owed:
        return None
    what = "পাওনা" if column == "receivable" else "দেনা"
    return Flag(code="over_settlement", level="warn",
                message=f"{d.party}-এর {what} {bn_money(owed)}, কিন্তু লেনদেন {bn_money(settled)} — বাকিটা অগ্রিম হিসেবে থাকবে",
                detail={"owed": str(owed)})


def _flag_negative_money(conn, org_id, d: ParsedDraft) -> Flag | None:
    t = d.transaction_type
    if d.amount is None or t == "unknown" or t in INCOMING:
        return None
    out = {m: a for m, a in sides(d) if m in MONEY_METHODS and a}
    if d.fee and out:
        first = next(iter(out))
        out[first] += d.fee
    if not out:
        return None
    balances = {r["role"]: r["balance"] for r in reports._balances(conn, org_id, None, None) if r["role"] in out}
    short_of = {m: balances.get(m, Decimal(0)) for m, a in out.items() if balances.get(m, Decimal(0)) < a}
    if not short_of:
        return None
    m, have = next(iter(short_of.items()))
    return Flag(code="negative_money", level="warn",
                message=f"এই লেনদেনে {m} হিসাবে টাকা কম পড়বে (আছে {bn_money(have)}) — কোনো বিক্রি বা জমা বাদ পড়েছে?",
                detail={k: str(v) for k, v in short_of.items()})


def _flag_date(conn, org_id, d: ParsedDraft) -> Flag | None:
    if d.entry_date > clock.today():
        return Flag(code="future_date", level="block", message=f"তারিখ {d.entry_date} ভবিষ্যতের — ঠিক আছে তো?")
    closed = conn.execute(
        "SELECT 1 FROM fiscal_periods WHERE organization_id = %s AND %s BETWEEN starts_on AND ends_on AND is_closed",
        (org_id, d.entry_date)).fetchone()
    if closed:
        # A warning only: the ledger itself refuses the posting, with its own message.
        return Flag(code="closed_period", level="warn", message=f"{d.entry_date} তারিখের হিসাব বছর বন্ধ — তারিখ বদলান")
    return None


def with_flags(conn, org_id, d: ParsedDraft, draft_id=None) -> ParsedDraft:
    """Recompute the flags that depend on the books; keep the ones set at capture."""
    flags = [f for f in d.flags if f.code in STATIC_FLAGS]
    if not d.missing:
        if f := _flag_duplicate(conn, org_id, d, draft_id):
            flags.append(f)
        for check in (_flag_unusual, _flag_similar_party, _flag_overpaid, _flag_negative_money, _flag_date):
            if f := check(conn, org_id, d):
                flags.append(f)
    d.flags = flags
    return d


def _flag_multiple_amounts(text: str, d: ParsedDraft) -> Flag | None:
    """Rule parser only: it reads one transaction per note. Extra amounts it could not place may be a second
    transaction or a split payment, so a person must look."""
    explained = {v for v in (d.amount, d.discount, d.vat, d.interest, d.fee) if v is not None}
    extra = sorted({a.value for a in find_amounts(rules.PERCENT.sub(" ", prep(text)))} - explained)
    if not extra:
        return None
    return Flag(code="multiple_amounts", level="block",
                message="নোটে আরও টাকার অঙ্ক আছে (" + ", ".join(bn_money(v) for v in extra)
                        + ") — একাধিক লেনদেন বা ভাগ করে পরিশোধ হতে পারে; মিলিয়ে দেখুন",
                detail={"amounts": [str(v) for v in extra]})


# --- Parsing --------------------------------------------------------------------------------

def _parse(conn, org_id, source: dict, text: str | None, images: list, today: date, use_llm: bool | None
           ) -> tuple[list[ParsedDraft], str]:
    """Turn one source into drafts. Returns (drafts, parser name). The LLM segments and extracts when one is
    configured; the rule parser is the offline fallback and a cross-check."""
    parties = known_parties(conn, org_id)
    rule = rules.parse(text, today, parties) if text else None
    if rule:
        event("parse.rules", org_id=org_id, transaction_type=rule.transaction_type, amount=rule.amount,
              payment_method=rule.payment_method, confidence=rule.confidence)
    client = ai.llm(conn=conn) if use_llm is not False else None
    if client is not None:
        task = "vision" if images else "extract"
        result, drafts, raw = extract.run(client, text, images, today, parties)
        ai.record(conn, org_id, source["id"], task, result)
        parser = f"{client.provider}:{client.model}"
        if result.ok:
            if images and raw.transcript and not source["transcript"]:
                conn.execute("UPDATE sources SET transcript = %s, transcript_by = %s WHERE id = %s",
                             (raw.transcript, parser, source["id"]))
                source["transcript"] = raw.transcript
            if not drafts:
                why = "; ".join(raw.ignored) or "কোনো লেনদেন পাওয়া যায়নি"
                drafts = [ParsedDraft(entry_date=today, description=(text or raw.transcript or "").strip()[:500],
                                      confidence=0.1, notes=[f"AI কোনো লেনদেন খুঁজে পায়নি: {why}"])]
            if rule and len(drafts) == 1 and rule.transaction_type != "unknown" and \
                    (rule.transaction_type != drafts[0].transaction_type or
                     (rule.amount is not None and drafts[0].amount is not None and rule.amount != drafts[0].amount)):
                drafts[0].flags.append(Flag(
                    code="parsers_disagree", level="warn",
                    message=f"নিয়ম-ভিত্তিক পার্সার ভিন্ন ফল দিয়েছে ({rule.transaction_type}, {bn_money(rule.amount)}) — মিলিয়ে দেখুন",
                    detail={"rules": {"transaction_type": rule.transaction_type, "amount": str(rule.amount)}}))
            return drafts, parser
        issues.record(conn, org_id, "system_error", task, f"{parser} failed: {result.error}", source_id=source["id"],
                      context={"fell_back_to": "rules" if rule else None})
    if rule is None:
        raise CaptureError("ছবি পড়তে AI দরকার — AI চালু নেই অথবা কল ব্যর্থ হয়েছে (ছবিটি সংরক্ষিত আছে)")
    if f := _flag_multiple_amounts(text, rule):
        rule.flags.append(f)
    return [rule], "rules"


def new_source(conn, org_id, kind: str, *, text: str | None = None, file: dict | None = None,
               transcript: str | None = None, transcript_by: str | None = None, user_id=None) -> dict:
    f = file or {}
    return conn.execute(
        """INSERT INTO sources (organization_id, kind, file_path, sha256, mime, bytes, text, transcript, transcript_by, created_by)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
        (org_id, kind, f.get("file_path"), f.get("sha256"), f.get("mime"), f.get("bytes"), text, transcript,
         transcript_by, user_id)).fetchone()


def _same_evidence(conn, org_id, source: dict) -> Flag | None:
    if not source["sha256"]:
        return None
    earlier = conn.execute(
        "SELECT id, created_at FROM sources WHERE organization_id = %s AND sha256 = %s AND id <> %s AND kind <> 'report' "
        "ORDER BY created_at LIMIT 1", (org_id, source["sha256"], source["id"])).fetchone()
    if not earlier:
        return None
    return Flag(code="same_evidence", level="block",
                message=f"এই একই ফাইল আগেও জমা দেওয়া হয়েছে ({earlier['created_at']:%d-%m-%Y}) — আবার পোস্ট করবেন?",
                detail={"source_id": str(earlier["id"])})


def process_source(conn, org_id, source: dict, text: str | None, images=(), *, user_id=None,
                   today: date | None = None, use_llm: bool | None = None) -> list[dict]:
    """Parse a stored source and save one draft per transaction found. Returns the draft rows."""
    today = today or clock.today()
    drafts, parser = _parse(conn, org_id, source, text, list(images), today, use_llm)
    evidence = _same_evidence(conn, org_id, source)
    source_text = (text or source["transcript"] or "").strip() or "(ছবি)"
    kind = {"voice": "voice", "image": "image"}.get(source["kind"], "text")
    rows = []
    with conn.transaction():
        for i, d in enumerate(drafts):
            d = complete(d)
            if evidence:
                d.flags.append(evidence)
            proposal = d.model_dump(mode="json")
            d = with_flags(conn, org_id, d)
            row = conn.execute(
                """INSERT INTO drafts (organization_id, source, source_text, parsed, proposal, parser, confidence, status,
                                       created_by, source_id, segment_index)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
                (org_id, kind, source_text, Jsonb(d.model_dump(mode="json")), Jsonb(proposal), parser, d.confidence,
                 _status(d), user_id, source["id"], i)).fetchone()
            _audit(conn, org_id, user_id, "capture", row["id"],
                   {"parser": parser, "text": source_text, "source_id": str(source["id"]), "segment": i, "of": len(drafts)})
            _draft_event("draft.captured", row, user_id, source=kind, parser=parser, text=short(source_text),
                         segment=i, of=len(drafts), flags=[f.code for f in d.flags] or None)
            rows.append(row)
    return rows


def capture_text(conn, org_id, text: str, kind: str = "text", user_id=None, today: date | None = None,
                 use_llm: bool | None = None) -> dict:
    """Capture a typed note (or one the browser already transcribed). Returns {source, drafts}."""
    voice = kind == "voice"
    source = new_source(conn, org_id, "voice" if voice else "text", text=None if voice else text, user_id=user_id,
                        transcript=text if voice else None, transcript_by="browser" if voice else None)
    return {"source": source, "drafts": process_source(conn, org_id, source, text, user_id=user_id, today=today,
                                                       use_llm=use_llm)}


def capture(conn: psycopg.Connection, org_id, text: str, source: str = "text", user_id=None,
            today: date | None = None, use_llm: bool | None = None) -> dict:
    """Capture a note and return its first draft (a note with one transaction has exactly one)."""
    return capture_text(conn, org_id, text, source, user_id, today, use_llm)["drafts"][0]


def transcribe(conn, org_id, source: dict, audio: bytes, browser_transcript: str | None = None) -> str | None:
    """Speech-to-text for a stored clip. Falls back to the browser's transcript; logs an issue on failure."""
    text, by = None, None
    engine = ai.stt(conn=conn)
    if engine is not None:
        result = engine.transcribe(audio, source["mime"])
        ai.record(conn, org_id, source["id"], "stt", result)
        if result.ok:
            text, by = result.text.strip(), f"{engine.provider}:{engine.model}"
        else:
            issues.record(conn, org_id, "system_error", "stt", f"{engine.provider}:{engine.model} failed: {result.error}",
                          source_id=source["id"], context={"browser_transcript": browser_transcript})
    if not text and browser_transcript and browser_transcript.strip():
        text, by = browser_transcript.strip(), "browser"
    if text:
        conn.execute("UPDATE sources SET transcript = %s, transcript_by = %s WHERE id = %s", (text, by, source["id"]))
        source["transcript"], source["transcript_by"] = text, by
    return text


def capture_voice(conn, org_id, audio: bytes, mime: str, *, browser_transcript: str | None = None, user_id=None,
                  today: date | None = None, use_llm: bool | None = None) -> dict:
    """Store a voice clip, transcribe it, and draft every transaction in it.

    The clip is stored first, so it survives a failed transcription."""
    file = storage.save(org_id, audio, mime)
    source = new_source(conn, org_id, "voice", file=file, user_id=user_id)
    text = transcribe(conn, org_id, source, audio, browser_transcript)
    if not text:
        if ai.stt(conn=conn) is None:    # a failed provider call is already logged by transcribe()
            issues.record(conn, org_id, "system_error", "stt", "voice clip captured but no speech-to-text provider is "
                          "configured and the browser sent no transcript", source_id=source["id"])
        raise CaptureError("কথা বোঝা যায়নি — আবার বলুন বা লিখে দিন (ভয়েস ক্লিপ সংরক্ষিত আছে)")
    return {"source": source, "drafts": process_source(conn, org_id, source, text, user_id=user_id, today=today,
                                                       use_llm=use_llm)}


def capture_image(conn, org_id, image: bytes, mime: str, *, note: str | None = None, user_id=None,
                  today: date | None = None) -> dict:
    """Store a receipt photo and draft the transactions the vision model reads from it."""
    note = (note or "").strip() or None
    file = storage.save(org_id, image, mime)
    source = new_source(conn, org_id, "image", file=file, text=note, user_id=user_id)
    if ai.llm(conn=conn) is None:
        cap = ai.settings.load(conn)["cap_reached"]
        why = f"{cap} AI spending cap reached" if cap else "no AI provider is configured"
        issues.record(conn, org_id, "system_error", "vision", f"receipt photo captured but {why}", source_id=source["id"])
        raise CaptureError(f"ছবি পড়তে AI দরকার — {'খরচের সীমা পূর্ণ' if cap else 'AI চালু নেই'} (ছবিটি সংরক্ষিত আছে)")
    drafts = process_source(conn, org_id, source, None, [ai.Image(image, file["mime"])], user_id=user_id, today=today)
    if note:
        for d in drafts:
            _audit(conn, org_id, user_id, "note", d["id"], {"note": note})
    return {"source": source, "drafts": drafts}


# --- Draft lifecycle ------------------------------------------------------------------------

def _status(d: ParsedDraft) -> str:
    return "needs_clarification" if d.missing else "ready_for_review"


def _save(conn, org_id, draft_id, d: ParsedDraft) -> dict:
    d = with_flags(conn, org_id, d, draft_id)
    return conn.execute(
        """UPDATE drafts SET parsed = %s, status = %s, confidence = %s, updated_at = now()
            WHERE organization_id = %s AND id = %s RETURNING *""",
        (Jsonb(d.model_dump(mode="json")), _status(d), d.confidence, org_id, draft_id),
    ).fetchone()


def get_draft(conn, org_id, draft_id, lock: bool = False) -> dict:
    row = conn.execute("SELECT * FROM drafts WHERE organization_id = %s AND id = %s" + (" FOR UPDATE" if lock else ""),
                       (org_id, draft_id)).fetchone()
    if row is None:
        raise LedgerError("draft not found")
    return row


def _editable(row) -> ParsedDraft:
    if row["status"] in ("posted", "rejected"):
        raise NeedsAction(f"draft is already {row['status']}")
    return ParsedDraft.model_validate(row["parsed"])


def answer(conn, org_id, draft_id, field: str, value: str, user_id=None) -> dict:
    """Apply a reply to a clarifying question."""
    with conn.transaction():
        row = get_draft(conn, org_id, draft_id, lock=True)
        d = _editable(row)
        value = (value or "").strip()
        if field in AMOUNT_FIELDS:
            amt = main_amount(value)
            if amt is None:
                event("draft.answer_unreadable", logging.WARNING, org_id=org_id, draft_id=draft_id, field=field,
                      value=short(value, 80))
                raise NeedsAction("could not read an amount from the answer")
            setattr(d, field, amt)
        elif field in ("payment_method", "transfer_to", "transaction_type", "party", "expense_category"):
            setattr(d, field, value or None)
            if field == "payment_method":
                d.payments = []     # one method chosen: it replaces any split
        else:
            raise LedgerError(f"unknown field {field}")
        try:
            d = complete(ParsedDraft.model_validate(d.model_dump()))
        except ValueError as e:
            raise LedgerError(f"invalid value: {str(e)[:200]}") from None
        _audit(conn, org_id, user_id, "answer", draft_id, {field: value})
        row = _save(conn, org_id, draft_id, d)
    _draft_event("draft.answered", row, user_id, field=field, value=short(value, 80))
    return row


def edit(conn, org_id, draft_id, patch: dict, user_id=None) -> dict:
    """Accountant edits fields of a draft before posting."""
    with conn.transaction():
        row = get_draft(conn, org_id, draft_id, lock=True)
        d = _editable(row)
        data = d.model_dump()
        changed = {k: (None if v == "" else v) for k, v in patch.items() if k in EDITABLE}
        if changed.get("payment_method") and "payments" not in changed:
            changed["payments"] = []
        if "payments" in changed and changed["payments"] is None:
            changed["payments"] = []
        data.update(changed)
        try:
            d = complete(ParsedDraft.model_validate(data))
        except ValueError as e:
            raise LedgerError(f"invalid value: {str(e)[:200]}") from None
        changes = {k: str(v) for k, v in patch.items() if k in EDITABLE}
        _audit(conn, org_id, user_id, "edit", draft_id, changes)
        row = _save(conn, org_id, draft_id, d)
    _draft_event("draft.edited", row, user_id, changes=changes, ignored=sorted(set(patch) - EDITABLE) or None)
    return row


def _party_id(conn, org_id, name: str | None, tx_type: str):
    if not name:
        return None
    row = conn.execute("SELECT id FROM parties WHERE organization_id = %s AND lower(name) = lower(%s)",
                       (org_id, name)).fetchone()
    if row:
        return row["id"]
    kind = "customer" if tx_type in CUSTOMER_TYPES else "supplier"
    pid = conn.execute("INSERT INTO parties (organization_id, name, kind) VALUES (%s, %s, %s) RETURNING id",
                       (org_id, name, kind)).fetchone()["id"]
    event("party.created", org_id=org_id, party_id=pid, name=name, kind=kind)
    return pid


def approve(conn, org_id, draft_id, user_id=None, acknowledge=()) -> dict:
    """Post a ready draft through the ledger engine. Returns the journal entry.

    `acknowledge` lists the codes of blocking flags the person has explicitly confirmed
    ("all" confirms every one). A blocking flag that is not acknowledged stops the posting."""
    with conn.transaction():
        row = get_draft(conn, org_id, draft_id, lock=True)
        d = _editable(row)
        d = with_flags(conn, org_id, complete(d), draft_id)
        if d.missing:
            raise NeedsAction("draft still needs: " + ", ".join(d.missing))
        blocking = [f for f in d.flags if f.level == "block" and acknowledge != "all" and f.code not in acknowledge]
        if blocking:
            err = NeedsAction("needs confirmation: " + "; ".join(f.message for f in blocking))
            err.flags = [f.model_dump() for f in blocking]
            raise err
        lines = [Line(role=l.role, debit=l.debit, credit=l.credit, party_id=_party_id(conn, org_id, l.party, d.transaction_type))
                 for l in d.lines]
        # A note with several transactions: each entry's memo is its own part, not the whole note.
        several = conn.execute("SELECT count(*) AS n FROM drafts WHERE source_id = %s", (row["source_id"],)).fetchone()["n"] > 1
        memo = (d.description if several and d.description else row["source_text"])[:500]
        je = ledger.post(conn, org_id, Entry(d.entry_date, d.transaction_type, lines, memo, source_draft_id=draft_id),
                         posted_by=user_id)
        confirmed = [f.code for f in d.flags if f.level == "block"]
        _audit(conn, org_id, user_id, "approve", draft_id,
               {"entry_id": str(je["id"]), "confirmed_flags": confirmed,
                "warnings": [f.code for f in d.flags if f.level == "warn"]})
        conn.execute("UPDATE drafts SET parsed = %s, status = 'posted', updated_at = now() WHERE id = %s",
                     (Jsonb(d.model_dump(mode="json")), draft_id))
    event("draft.approved", org_id=org_id, draft_id=draft_id, entry_id=je["id"], number=je["number"],
          user_id=user_id, confirmed_flags=confirmed or None)
    return je


def reject(conn, org_id, draft_id, user_id=None, reason: str = "") -> dict:
    with conn.transaction():
        row = conn.execute(
            """UPDATE drafts SET status = 'rejected', updated_at = now()
                WHERE organization_id = %s AND id = %s AND status IN ('needs_clarification', 'ready_for_review')
            RETURNING *""", (org_id, draft_id)).fetchone()
        if row is None:
            _editable(get_draft(conn, org_id, draft_id))    # raises: not found, or already posted/rejected
            raise LedgerError("draft could not be rejected")
        _audit(conn, org_id, user_id, "reject", draft_id, {"reason": reason})
    _draft_event("draft.rejected", row, user_id, reason=reason or None)
    return row


def queue(conn, org_id, statuses=("needs_clarification", "ready_for_review"), limit: int = 200) -> list[dict]:
    return conn.execute(
        """SELECT d.*, s.kind AS source_kind, s.mime AS source_mime, (s.file_path IS NOT NULL) AS has_file,
                  (SELECT count(*) FROM drafts x WHERE x.source_id = d.source_id) AS source_drafts
             FROM drafts d LEFT JOIN sources s ON s.id = d.source_id
            WHERE d.organization_id = %s AND d.status = ANY(%s)
            ORDER BY d.created_at DESC, d.segment_index LIMIT %s""",
        (org_id, list(statuses), limit),
    ).fetchall()


def _audit(conn, org_id, user_id, action, entity_id, detail):
    conn.execute(
        "INSERT INTO audit_log (organization_id, actor_id, action, entity, entity_id, detail) VALUES (%s,%s,%s,'draft',%s,%s)",
        (org_id, user_id, action, entity_id, Jsonb(detail)),
    )


def _draft_event(name, row, user_id, **fields):
    p = row["parsed"]
    event(name, org_id=row["organization_id"], draft_id=row["id"], status=row["status"],
          transaction_type=p.get("transaction_type"), amount=p.get("amount"), payment_method=p.get("payment_method"),
          missing=p.get("missing") or None, confidence=p.get("confidence"), user_id=user_id, **fields)
