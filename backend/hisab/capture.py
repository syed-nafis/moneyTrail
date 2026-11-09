"""Capture → clarify → review → post workflow for drafts."""
from datetime import date

import psycopg
from psycopg.types.json import Jsonb

from . import ledger, llm, rules
from .ledger import Entry, LedgerError, Line
from .numbers import main_amount
from .vouchers import ParsedDraft, complete

LLM_THRESHOLD = 0.7
CUSTOMER_TYPES = {"sale", "receipt", "other_income"}


def known_parties(conn, org_id) -> list[str]:
    return [r["name"] for r in conn.execute("SELECT name FROM parties WHERE organization_id = %s", (org_id,))]


def _duplicate_note(conn, org_id, d: ParsedDraft, exclude_id=None) -> str | None:
    if d.amount is None:
        return None
    row = conn.execute(
        """SELECT count(*) AS n FROM drafts
            WHERE organization_id = %s AND status IN ('ready_for_review', 'needs_clarification', 'posted')
              AND parsed->>'transaction_type' = %s AND (parsed->>'amount')::numeric = %s
              AND parsed->>'entry_date' = %s AND id IS DISTINCT FROM %s""",
        (org_id, d.transaction_type, d.amount, d.entry_date.isoformat(), exclude_id),
    ).fetchone()
    return "একই দিনে একই পরিমাণের একই লেনদেন আগেই আছে — ডুপ্লিকেট কিনা দেখুন" if row["n"] else None


def _status(d: ParsedDraft) -> str:
    return "needs_clarification" if d.missing else "ready_for_review"


def _save(conn, org_id, draft_id, d: ParsedDraft) -> dict:
    return conn.execute(
        """UPDATE drafts SET parsed = %s, status = %s, confidence = %s, updated_at = now()
            WHERE organization_id = %s AND id = %s RETURNING *""",
        (Jsonb(d.model_dump(mode="json")), _status(d), d.confidence, org_id, draft_id),
    ).fetchone()


def capture(conn: psycopg.Connection, org_id, text: str, source: str = "text", user_id=None,
            today: date | None = None, use_llm: bool | None = None) -> dict:
    today = today or date.today()
    parties = known_parties(conn, org_id)
    d = rules.parse(text, today, parties)
    parser = "rules"
    if (use_llm if use_llm is not None else llm.enabled()) and d.confidence < LLM_THRESHOLD:
        better = llm.parse(text, today, parties)
        if better is not None:
            d, parser = better, f"llm:{llm.MODEL}"
    d = complete(d)
    if note := _duplicate_note(conn, org_id, d):
        d.notes.append(note)
    row = conn.execute(
        """INSERT INTO drafts (organization_id, source, source_text, parsed, parser, confidence, status, created_by)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING *""",
        (org_id, source, text, Jsonb(d.model_dump(mode="json")), parser, d.confidence, _status(d), user_id),
    ).fetchone()
    _audit(conn, org_id, user_id, "capture", row["id"], {"parser": parser, "text": text})
    return row


def get_draft(conn, org_id, draft_id) -> dict:
    row = conn.execute("SELECT * FROM drafts WHERE organization_id = %s AND id = %s", (org_id, draft_id)).fetchone()
    if row is None:
        raise LedgerError("draft not found")
    return row


def _editable(row) -> ParsedDraft:
    if row["status"] in ("posted", "rejected"):
        raise LedgerError(f"draft is already {row['status']}")
    return ParsedDraft.model_validate(row["parsed"])


def answer(conn, org_id, draft_id, field: str, value: str, user_id=None) -> dict:
    """Apply a reply to a clarifying question."""
    row = get_draft(conn, org_id, draft_id)
    d = _editable(row)
    value = (value or "").strip()
    if field == "amount":
        amt = main_amount(value)
        if amt is None:
            raise LedgerError("could not read an amount from the answer")
        d.amount = amt
    elif field in ("payment_method", "transfer_to", "transaction_type", "party", "expense_category"):
        setattr(d, field, value or None)
    else:
        raise LedgerError(f"unknown field {field}")
    d = complete(ParsedDraft.model_validate(d.model_dump()))
    _audit(conn, org_id, user_id, "answer", draft_id, {field: value})
    return _save(conn, org_id, draft_id, d)


def edit(conn, org_id, draft_id, patch: dict, user_id=None) -> dict:
    """Accountant edits fields of a draft before posting."""
    row = get_draft(conn, org_id, draft_id)
    d = _editable(row)
    allowed = {"transaction_type", "amount", "entry_date", "payment_method", "transfer_to", "party", "expense_category"}
    data = d.model_dump()
    data.update({k: v for k, v in patch.items() if k in allowed})
    d = complete(ParsedDraft.model_validate(data))
    _audit(conn, org_id, user_id, "edit", draft_id, {k: str(v) for k, v in patch.items() if k in allowed})
    return _save(conn, org_id, draft_id, d)


def _party_id(conn, org_id, name: str | None, tx_type: str):
    if not name:
        return None
    row = conn.execute("SELECT id FROM parties WHERE organization_id = %s AND lower(name) = lower(%s)",
                       (org_id, name)).fetchone()
    if row:
        return row["id"]
    kind = "customer" if tx_type in CUSTOMER_TYPES else "supplier"
    return conn.execute("INSERT INTO parties (organization_id, name, kind) VALUES (%s, %s, %s) RETURNING id",
                        (org_id, name, kind)).fetchone()["id"]


def approve(conn, org_id, draft_id, user_id=None) -> dict:
    """Post a ready draft through the ledger engine. Returns the journal entry."""
    with conn.transaction():
        row = conn.execute("SELECT * FROM drafts WHERE organization_id = %s AND id = %s FOR UPDATE",
                           (org_id, draft_id)).fetchone()
        if row is None:
            raise LedgerError("draft not found")
        d = _editable(row)
        d = complete(d)
        if d.missing:
            raise LedgerError("draft still needs: " + ", ".join(d.missing))
        lines = [Line(role=l.role, debit=l.debit, credit=l.credit, party_id=_party_id(conn, org_id, l.party, d.transaction_type))
                 for l in d.lines]
        memo = row["source_text"][:500]
        je = ledger.post(conn, org_id, Entry(d.entry_date, d.transaction_type, lines, memo, source_draft_id=draft_id),
                         posted_by=user_id)
        conn.execute("UPDATE drafts SET status = 'posted', updated_at = now() WHERE id = %s", (draft_id,))
    return je


def reject(conn, org_id, draft_id, user_id=None, reason: str = "") -> dict:
    row = get_draft(conn, org_id, draft_id)
    _editable(row)
    _audit(conn, org_id, user_id, "reject", draft_id, {"reason": reason})
    return conn.execute("UPDATE drafts SET status = 'rejected', updated_at = now() WHERE id = %s RETURNING *",
                        (draft_id,)).fetchone()


def queue(conn, org_id, statuses=("needs_clarification", "ready_for_review"), limit: int = 200) -> list[dict]:
    return conn.execute(
        "SELECT * FROM drafts WHERE organization_id = %s AND status = ANY(%s) ORDER BY created_at DESC LIMIT %s",
        (org_id, list(statuses), limit),
    ).fetchall()


def _audit(conn, org_id, user_id, action, entity_id, detail):
    conn.execute(
        "INSERT INTO audit_log (organization_id, actor_id, action, entity, entity_id, detail) VALUES (%s,%s,%s,'draft',%s,%s)",
        (org_id, user_id, action, entity_id, Jsonb(detail)),
    )

