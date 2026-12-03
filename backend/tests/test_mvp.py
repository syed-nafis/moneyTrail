"""MVP behaviour: evidence, many transactions per capture, split payments, flags that need a
person's yes, voice and image capture, the issue log, provider adapters, and the extra ledger guards."""
import json
from datetime import date, timedelta
from decimal import Decimal

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient

from hisab import ai, api, capture, checks, clock, issues, ledger, reports, storage
from hisab.ai import extract
from hisab.ai.fake import FakeLLM, FakeSTT
from hisab.ai.gemini import GeminiLLM, GeminiSTT
from hisab.ai.soniox import SonioxSTT
from hisab.ledger import Entry, LedgerError, Line, NeedsAction
from hisab.vouchers import ParsedDraft, Payment, complete

T = date(2026, 11, 10)
WEBM = b"\x1aE\xdf\xa3 fake webm audio"
JPEG = b"\xff\xd8\xff fake jpeg"


def oid(org):
    return org["organization"]["id"]


def tx_json(**kw) -> dict:
    base = dict(transaction_type="sale", amount="5000", payment_method="cash", payments=[], transfer_to=None, party=None,
                expense_category=None, discount=None, vat=None, interest=None, fee=None, days_ago=0,
                description="বিক্রি", corrections=[], unclear=[], confidence=0.9)
    return {**base, **kw}


def extraction(*txs, transcript=None, ignored=()) -> dict:
    return {"transcript": transcript, "transactions": list(txs), "ignored": list(ignored)}


@pytest.fixture
def fake_llm(monkeypatch):
    def install(*replies):
        llm = FakeLLM(*replies)
        monkeypatch.setattr(ai, "llm", lambda name=None, **kw: llm)
        return llm
    return install


@pytest.fixture
def fake_stt(monkeypatch):
    def install(text, error=None):
        monkeypatch.setattr(ai, "stt", lambda name=None, **kw: FakeSTT(text, error))
    return install


def lines_of(d: ParsedDraft) -> set:
    return {(l.role, l.debit, l.credit, l.party) for l in d.lines}


# --- Split payments -------------------------------------------------------------------------

def test_sale_part_cash_part_credit():
    d = complete(ParsedDraft(transaction_type="sale", amount=Decimal(8000), entry_date=T, party="রহিম",
                             payments=[Payment(method="cash", amount=Decimal(5000)),
                                       Payment(method="credit", amount=Decimal(3000))]))
    assert d.missing == []
    assert lines_of(d) == {("cash", 5000, 0, None), ("ar", 3000, 0, "রহিম"), ("sales", 0, 8000, None)}


def test_purchase_paid_from_two_wallets_and_credit():
    d = complete(ParsedDraft(transaction_type="purchase", amount=Decimal(10000), entry_date=T, party="করিম",
                             payments=[Payment(method="cash", amount=Decimal(4000)), Payment(method="bkash", amount=Decimal(1000)),
                                       Payment(method="credit", amount=Decimal(5000))]))
    assert lines_of(d) == {("purchases", 10000, 0, None), ("cash", 0, 4000, None), ("bkash", 0, 1000, None),
                           ("ap", 0, 5000, "করিম")}


@pytest.mark.parametrize("kw,missing", [
    (dict(payments=[Payment(method="cash", amount=Decimal(5000)), Payment(method="credit", amount=Decimal(2000))],
          party="রহিম"), ["payments"]),                                  # parts do not add up to 8,000
    (dict(payments=[Payment(method="cash", amount=Decimal(5000)), Payment(method="credit", amount=Decimal(3000))]),
     ["party"]),                                                         # credit needs to know who owes
    (dict(transaction_type="drawing", payments=[Payment(method="cash", amount=Decimal(5000)),
                                                Payment(method="credit", amount=Decimal(3000))]), ["payments"]),
])
def test_bad_splits_ask_instead_of_posting(kw, missing):
    d = complete(ParsedDraft(**{"transaction_type": "sale", "amount": Decimal(8000), "entry_date": T, **kw}))
    assert d.missing == missing and d.lines == []


def test_single_part_split_becomes_plain_method():
    d = complete(ParsedDraft(transaction_type="sale", amount=Decimal(500), entry_date=T,
                             payments=[Payment(method="bkash", amount=Decimal(500))]))
    assert d.payment_method == "bkash" and d.payments == [] and d.missing == []


def test_split_sale_posts_and_party_owes_the_credit_part(conn, org):
    o = oid(org)
    d = capture.capture(conn, o, "test", today=T, use_llm=False)
    d = capture.edit(conn, o, d["id"], {"transaction_type": "sale", "amount": "8000", "party": "রহিম",
                                        "payments": [{"method": "cash", "amount": "5000"}, {"method": "credit", "amount": "3000"}]})
    assert d["status"] == "ready_for_review"
    je = capture.approve(conn, o, d["id"], acknowledge="all")
    assert sum(l["debit"] for l in je["lines"]) == 8000 and len(je["lines"]) == 3
    assert {p["name"]: p["receivable"] for p in reports.party_balances(conn, o)} == {"রহিম": 3000}
    assert checks.run_all(conn, o, T)["errors"] == 0
    # choosing one method afterwards is impossible (posted), but on a new draft it replaces the split
    d2 = capture.capture(conn, o, "test 2", today=T, use_llm=False)
    d2 = capture.edit(conn, o, d2["id"], {"transaction_type": "sale", "amount": "900",
                                          "payments": [{"method": "cash", "amount": "500"}, {"method": "bkash", "amount": "300"}]})
    assert d2["parsed"]["missing"] == ["payments"]
    d2 = capture.answer(conn, o, d2["id"], "payment_method", "cash")
    assert d2["status"] == "ready_for_review" and d2["parsed"]["payments"] == []


# --- Many transactions per capture, self-corrections, never guessing ------------------------------

def test_one_note_with_four_transactions_makes_four_drafts(conn, org, fake_llm):
    o = oid(org)
    llm = fake_llm(extraction(
        tx_json(amount="5000", description="সবজি বিক্রি"),
        tx_json(transaction_type="expense", amount="600", expense_category="transport", description="ভ্যান ভাড়া"),
        tx_json(transaction_type="purchase", amount="60000", payment_method="credit", party="করিম ট্রেডার্স", description="চাল"),
        tx_json(transaction_type="drawing", amount="2000", description="বাসার জন্য")))
    out = capture.capture_text(conn, o, "৫ হাজার বিক্রি, ভ্যান ভাড়া ৬০০, করিম থেকে ৬০ হাজার বাকিতে, বাসার জন্য ২ হাজার", today=T)
    drafts = out["drafts"]
    assert [d["segment_index"] for d in drafts] == [0, 1, 2, 3]
    assert {d["source_id"] for d in drafts} == {out["source"]["id"]}
    assert [d["parsed"]["transaction_type"] for d in drafts] == ["sale", "expense", "purchase", "drawing"]
    assert all(d["status"] == "ready_for_review" and d["parser"] == "fake:fake-1" for d in drafts)
    assert "Known parties" in llm.calls[0]["text"] and "2026-11-10" in llm.calls[0]["text"]
    for d in drafts:
        capture.approve(conn, o, d["id"], acknowledge="all")
    memos = [e["memo"] for e in reports.journal(conn, o)]
    assert set(memos) == {"সবজি বিক্রি", "ভ্যান ভাড়া", "চাল", "বাসার জন্য"}     # each entry keeps its own part
    assert checks.run_all(conn, o, T)["errors"] == 0
    call = conn.execute("SELECT * FROM llm_calls WHERE source_id = %s", (out["source"]["id"],)).fetchone()
    assert call["task"] == "extract" and call["ok"] and call["input_tokens"] == 1000 and call["cost_usd"] is None


def test_self_correction_uses_final_value_and_shows_it(conn, org, fake_llm):
    fake_llm(extraction(tx_json(amount="6000", corrections=["amount: said 5,000, corrected to 6,000"])))
    d = capture.capture(conn, oid(org), "৫ হাজার বিক্রি ক্যাশে, না না ৬ হাজার", today=T)
    assert d["parsed"]["amount"] == "6000" and d["parsed"]["corrections"] == ["amount: said 5,000, corrected to 6,000"]
    assert d["proposal"]["amount"] == "6000"


def test_unclear_transfer_asks_where_money_came_from(conn, org, fake_llm):
    fake_llm(extraction(tx_json(transaction_type="transfer", amount="20000", payment_method=None, transfer_to="cash",
                                unclear=["source of the money not stated"])))
    d = capture.capture(conn, oid(org), "২০ হাজার তুললাম", today=T)
    assert d["status"] == "needs_clarification" and d["parsed"]["missing"] == ["payment_method"]
    assert any("অস্পষ্ট" in n for n in d["parsed"]["notes"])
    with pytest.raises(NeedsAction, match="still needs"):
        capture.approve(conn, oid(org), d["id"], acknowledge="all")


def test_llm_and_rules_disagreeing_is_flagged(conn, org, fake_llm):
    fake_llm(extraction(tx_json(transaction_type="receipt", amount="8000", party="রহিম")))
    d = capture.capture(conn, oid(org), "৫০০ টাকা বিক্রি ক্যাশে", today=T)
    assert [f["code"] for f in d["parsed"]["flags"]] == ["parsers_disagree", "over_settlement"]


def test_llm_failure_falls_back_to_rules_and_logs_an_issue(conn, org, fake_llm):
    o = oid(org)
    fake_llm("APITimeoutError: timed out")
    d = capture.capture(conn, o, "৫০০ টাকা বিক্রি ক্যাশে", today=T)
    assert d["parser"] == "rules" and d["status"] == "ready_for_review"
    issue = issues.listing(conn, o)[0]
    assert issue["kind"] == "system_error" and issue["stage"] == "extract" and "timed out" in issue["message"]
    assert issue["context"]["ai_calls"][0]["ok"] is False and issue["context"]["source"]["text"] == "৫০০ টাকা বিক্রি ক্যাশে"


def test_llm_finding_nothing_gives_one_draft_that_asks(conn, org, fake_llm):
    fake_llm(extraction(ignored=["greeting only"]))
    d = capture.capture(conn, oid(org), "ভাই কেমন আছেন", today=T)
    assert d["status"] == "needs_clarification" and "transaction_type" in d["parsed"]["missing"]


def test_rules_alone_flag_a_note_that_may_hold_several_transactions(conn, org):
    o = oid(org)
    d = capture.capture(conn, o, "আজ ৫ হাজার টাকা বিক্রি ক্যাশে আর ২ হাজার টাকা ভাড়া দিলাম বিকাশে", today=T, use_llm=False)
    flag = next(f for f in d["parsed"]["flags"] if f["code"] == "multiple_amounts")
    assert flag["level"] == "block" and flag["detail"]["amounts"] == ["2000.00"]
    with pytest.raises(NeedsAction, match="needs confirmation"):
        capture.approve(conn, o, d["id"])
    one = capture.capture(conn, o, "২২ হাজার ৫০০ টাকা বিক্রি, বিকাশে পেয়েছি", today=T, use_llm=False)
    assert one["parsed"]["flags"] == []


# --- Flags need an explicit yes --------------------------------------------------------------

def test_duplicate_needs_confirmation_and_batch_never_posts_it(conn, org):
    o = oid(org)
    first = capture.capture(conn, o, "৫০০ টাকা বিক্রি ক্যাশে", today=T, use_llm=False)
    capture.approve(conn, o, first["id"])
    dup = capture.capture(conn, o, "৫০০ টাকা বিক্রি ক্যাশে", today=T, use_llm=False)
    with pytest.raises(NeedsAction) as e:
        capture.approve(conn, o, dup["id"])
    assert [f["code"] for f in e.value.flags] == ["likely_duplicate"]
    assert conn.execute("SELECT status FROM drafts WHERE id = %s", (dup["id"],)).fetchone()["status"] == "ready_for_review"
    je = capture.approve(conn, o, dup["id"], acknowledge=["likely_duplicate"])
    audit = conn.execute("SELECT detail FROM audit_log WHERE entity_id = %s AND action = 'approve'", (dup["id"],)).fetchone()
    assert audit["detail"]["confirmed_flags"] == ["likely_duplicate"] and audit["detail"]["entry_id"] == str(je["id"])


def test_reversed_entry_is_not_a_duplicate(conn, org):
    o = oid(org)
    first = capture.capture(conn, o, "৫০০ টাকা বিক্রি ক্যাশে", today=T, use_llm=False)
    je = capture.approve(conn, o, first["id"])
    ledger.reverse(conn, o, je["id"], T)
    again = capture.capture(conn, o, "৫০০ টাকা বিক্রি ক্যাশে", today=T, use_llm=False)
    assert again["parsed"]["flags"] == []


def test_future_date_similar_party_and_unusual_amount(conn, org):
    o = oid(org)
    tomorrow = clock.today() + timedelta(days=1)
    d = capture.capture(conn, o, "৫০০ টাকা বিক্রি ক্যাশে", today=tomorrow, use_llm=False)
    assert [f["code"] for f in d["parsed"]["flags"]] == ["future_date"]

    conn.execute("INSERT INTO parties (organization_id, name, kind) VALUES (%s, 'করিম ট্রেডার্স', 'supplier')", (o,))
    d = capture.capture(conn, o, "x", today=T, use_llm=False)
    d = capture.edit(conn, o, d["id"], {"transaction_type": "purchase", "amount": "100", "payment_method": "credit",
                                        "party": "করিম ট্রেডাস"})
    flag = next(f for f in d["parsed"]["flags"] if f["code"] == "similar_party")
    assert flag["detail"]["existing"] == ["করিম ট্রেডার্স"]
    d = capture.edit(conn, o, d["id"], {"party": "করিম ট্রেডার্স"})
    assert d["parsed"]["flags"] == []

    for i in range(5):
        s = capture.capture(conn, o, f"{1000 + i} টাকা বিক্রি ক্যাশে", today=T, use_llm=False)
        capture.approve(conn, o, s["id"])
    big = capture.capture(conn, o, "৫ লাখ টাকা বিক্রি ক্যাশে", today=T, use_llm=False)
    assert [f["code"] for f in big["parsed"]["flags"]] == ["unusual_amount"]


def test_warnings_do_not_block(conn, org):
    o = oid(org)
    d = capture.capture(conn, o, "দোকান ভাড়া ১০ হাজার ক্যাশে দিলাম", today=T, use_llm=False)
    assert [(f["code"], f["level"]) for f in d["parsed"]["flags"]] == [("negative_money", "warn")]
    capture.approve(conn, o, d["id"])


# --- Evidence -------------------------------------------------------------------------------------

def test_original_proposal_and_source_cannot_change(conn, org):
    o = oid(org)
    d = capture.capture(conn, o, "৫০০ টাকা বিক্রি ক্যাশে", today=T, use_llm=False)
    edited = capture.edit(conn, o, d["id"], {"amount": "700"})
    assert edited["parsed"]["amount"] == "700" and edited["proposal"]["amount"] == "500.00"
    for sql in ("UPDATE drafts SET proposal = '{}' WHERE id = %s", "UPDATE drafts SET source_text = 'x' WHERE id = %s"):
        with pytest.raises(psycopg.errors.RaiseException, match="cannot be changed"):
            conn.execute(sql, (d["id"],))
    with pytest.raises(psycopg.errors.RaiseException, match="cannot be changed"):
        conn.execute("UPDATE sources SET text = 'x' WHERE id = %s", (d["source_id"],))
    with pytest.raises(psycopg.errors.RaiseException, match="cannot be deleted"):
        conn.execute("DELETE FROM sources WHERE id = %s", (d["source_id"],))


def test_voice_clip_is_stored_transcribed_and_linked(conn, org, fake_stt):
    o = oid(org)
    fake_stt("আজ ৫ হাজার টাকা বিক্রি ক্যাশে")
    out = capture.capture_voice(conn, o, WEBM, "audio/webm;codecs=opus", today=T, use_llm=False)
    src = conn.execute("SELECT * FROM sources WHERE id = %s", (out["source"]["id"],)).fetchone()
    assert src["kind"] == "voice" and src["transcript_by"] == "fake:fake-stt" and src["mime"] == "audio/webm"
    assert storage.read(src["file_path"]) == WEBM
    d = out["drafts"][0]
    assert d["source"] == "voice" and d["source_text"] == "আজ ৫ হাজার টাকা বিক্রি ক্যাশে" and d["parsed"]["flags"] == []
    stt = conn.execute("SELECT * FROM llm_calls WHERE source_id = %s", (src["id"],)).fetchone()
    assert stt["task"] == "stt" and stt["audio_seconds"] == 5
    with pytest.raises(psycopg.errors.RaiseException, match="cannot be changed once set"):
        conn.execute("UPDATE sources SET transcript = 'x' WHERE id = %s", (src["id"],))
    # the same clip again: every draft from it needs an explicit yes
    again = capture.capture_voice(conn, o, WEBM, "audio/webm", today=T, use_llm=False)
    assert {"same_evidence", "likely_duplicate"} <= {f["code"] for f in again["drafts"][0]["parsed"]["flags"]}


def test_failed_transcription_uses_browser_text_or_keeps_the_clip(conn, org, fake_stt):
    o = oid(org)
    fake_stt(None, error="HTTP 500")
    out = capture.capture_voice(conn, o, WEBM + b"1", "audio/webm", browser_transcript="৭০০ টাকা বিক্রি ক্যাশে", today=T,
                                use_llm=False)
    assert out["source"]["transcript_by"] == "browser" and out["drafts"][0]["parsed"]["amount"] == "700.00"
    with pytest.raises(capture.CaptureError):
        capture.capture_voice(conn, o, WEBM + b"2", "audio/webm", today=T, use_llm=False)
    kept = conn.execute("SELECT count(*) AS n FROM sources WHERE organization_id = %s AND transcript IS NULL", (o,)).fetchone()
    assert kept["n"] == 1
    assert [i["stage"] for i in issues.listing(conn, o)] == ["stt", "stt"]
    with pytest.raises(storage.StorageError, match="unsupported"):
        capture.capture_voice(conn, o, b"MZ", "application/x-msdownload", today=T)


def test_receipt_photo_becomes_a_draft_with_the_image_attached(conn, org, fake_llm):
    o = oid(org)
    llm = fake_llm(extraction(tx_json(transaction_type="purchase", amount="12450", payment_method="cash",
                                      party="মেসার্স রহমান স্টোর", description="চাল, ডাল, তেল", days_ago=2),
                              transcript="মেসার্স রহমান স্টোর 08/11/2026 মোট 12,450"))
    out = capture.capture_image(conn, o, JPEG, "image/jpeg", today=T)
    d = out["drafts"][0]
    assert d["source"] == "image" and d["parsed"]["entry_date"] == "2026-11-08" and d["status"] == "ready_for_review"
    assert d["source_text"].startswith("মেসার্স রহমান স্টোর")
    assert llm.calls[0]["images"][0].mime == "image/jpeg" and llm.calls[0]["images"][0].data == JPEG
    assert conn.execute("SELECT task FROM llm_calls WHERE source_id = %s", (out["source"]["id"],)).fetchone()["task"] == "vision"


def test_receipt_photo_without_ai_is_kept_and_logged(conn, org):
    o = oid(org)
    with pytest.raises(capture.CaptureError):
        capture.capture_image(conn, o, JPEG + b"x", "image/jpeg", today=T)
    assert conn.execute("SELECT count(*) AS n FROM sources WHERE organization_id = %s AND kind = 'image'", (o,)).fetchone()["n"] == 1
    assert issues.listing(conn, o)[0]["stage"] == "vision"


# --- Ledger guards --------------------------------------------------------------------------------

def test_database_refuses_entry_without_lines_and_cross_org_lines(conn, org):
    from hisab.coa import create_organization
    o = oid(org)
    with pytest.raises(psycopg.errors.RaiseException, match="has no lines"):
        with conn.transaction():
            conn.execute("INSERT INTO journal_entries (organization_id, entry_date, transaction_type) VALUES (%s,%s,'x')", (o, T))
    other = oid(create_organization(conn, "Other Shop", today=T))
    foreign = conn.execute("SELECT id FROM accounts WHERE organization_id = %s AND role = 'cash'", (other,)).fetchone()["id"]
    with pytest.raises(psycopg.errors.RaiseException, match="another organization"):
        with conn.transaction():
            je = conn.execute("INSERT INTO journal_entries (organization_id, entry_date, transaction_type) VALUES (%s,%s,'x') "
                              "RETURNING id", (o, T)).fetchone()
            conn.execute("INSERT INTO journal_lines (journal_entry_id, account_id, debit) VALUES (%s,%s,100)", (je["id"], foreign))


def test_far_future_date_is_refused_without_opening_periods(conn, org):
    o = oid(org)
    entry = Entry(date(2999, 1, 1), "sale", [Line(role="cash", debit=1), Line(role="sales", credit=1)])
    with pytest.raises(LedgerError, match="too far in the future"):
        ledger.post(conn, o, entry)
    assert conn.execute("SELECT count(*) AS n FROM fiscal_periods WHERE organization_id = %s", (o,)).fetchone()["n"] == 1


def test_reject_cannot_overwrite_a_posted_draft(conn, org):
    o = oid(org)
    d = capture.capture(conn, o, "৫০০ টাকা বিক্রি ক্যাশে", today=T, use_llm=False)
    capture.approve(conn, o, d["id"])
    with pytest.raises(NeedsAction, match="already posted"):
        capture.reject(conn, o, d["id"])
    assert conn.execute("SELECT status FROM drafts WHERE id = %s", (d["id"],)).fetchone()["status"] == "posted"
    assert checks.run_all(conn, o, T)["errors"] == 0


# --- Provider adapters (HTTP mocked) and prices -----------------------------------------------------

def test_gemini_adapter_request_and_reply(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"], seen["key"], seen["body"] = str(request.url), request.headers["x-goog-api-key"], json.loads(request.content)
        reply = json.dumps(extraction(tx_json(amount="1150", vat="150")))
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": reply}]}}],
                                         "usageMetadata": {"promptTokenCount": 900, "candidatesTokenCount": 120,
                                                           "thoughtsTokenCount": 30}})
    llm = GeminiLLM(transport=httpx.MockTransport(handler))
    result, drafts, _ = extract.run(llm, "১১৫০ টাকা বিক্রি ভ্যাট সহ", [ai.Image(JPEG, "image/jpeg")], T, ["সুমন"])
    assert result.ok and (result.input_tokens, result.output_tokens) == (900, 150)
    assert drafts[0].amount == Decimal("1150") and drafts[0].vat == Decimal("150")
    assert seen["url"].endswith("/models/gemini-2.5-flash:generateContent") and seen["key"] == "k"
    parts = seen["body"]["contents"][0]["parts"]
    assert parts[0]["inline_data"]["mime_type"] == "image/jpeg" and "সুমন" in parts[1]["text"]
    assert seen["body"]["generationConfig"] == {"responseMimeType": "application/json"}
    assert ai.cost_usd("gemini", "gemini-2.5-flash", 900, 150) == Decimal("0.000645")

    bad = GeminiLLM(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={
        "candidates": [{"content": {"parts": [{"text": '{"transactions": "oops"}'}]}}]})))
    assert "did not match the schema" in bad.extract("s", "t", [], extract.Extraction).error
    down = GeminiLLM(transport=httpx.MockTransport(lambda r: httpx.Response(503, text="overloaded")))
    assert "HTTP 503" in down.extract("s", "t", [], extract.Extraction).error

    stt = GeminiSTT(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={
        "candidates": [{"content": {"parts": [{"text": " ৫০০ টাকা বিক্রি "}]}}], "usageMetadata": {"promptTokenCount": 200}})))
    assert stt.transcribe(WEBM, "audio/webm").text == "৫০০ টাকা বিক্রি"


def test_soniox_adapter_flow(monkeypatch):
    monkeypatch.setenv("SONIOX_API_KEY", "k")
    calls, polls = [], iter(["queued", "transcribing", "completed"])

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/v1")
        calls.append(f"{request.method} {path}")
        assert request.headers["authorization"] == "Bearer k"
        if request.method == "DELETE":
            return httpx.Response(204)
        if path == "/files":
            return httpx.Response(201, json={"id": "f1"})
        if path == "/transcriptions":
            body = json.loads(request.content)
            assert body == {"model": "stt-async-v6", "file_id": "f1", "language_hints": ["bn", "en"]}
            return httpx.Response(201, json={"id": "t1", "status": "queued"})
        if path == "/transcriptions/t1":
            return httpx.Response(200, json={"id": "t1", "status": next(polls), "audio_duration_ms": 7200})
        return httpx.Response(200, json={"id": "t1", "text": "৫০০ টাকা বিক্রি"})

    out = SonioxSTT(transport=httpx.MockTransport(handler), sleep=lambda s: None).transcribe(WEBM, "audio/webm")
    assert out.text == "৫০০ টাকা বিক্রি" and out.audio_seconds == 7.2 and out.error is None
    assert calls == ["POST /files", "POST /transcriptions", "GET /transcriptions/t1", "GET /transcriptions/t1",
                     "GET /transcriptions/t1", "GET /transcriptions/t1/transcript", "DELETE /transcriptions/t1", "DELETE /files/f1"]
    assert ai.cost_usd("soniox", "stt-async-v6", audio_seconds=3600) == Decimal("0.100000")
    failed = SonioxSTT(transport=httpx.MockTransport(lambda r: httpx.Response(401, json={})), sleep=lambda s: None)
    assert "401" in failed.transcribe(WEBM, "audio/webm").error


def test_prices_and_provider_selection(monkeypatch):
    assert ai.cost_usd("anthropic", "claude-haiku-5-5", 2000, 600) == Decimal("0.000500")
    assert ai.cost_usd("anthropic", "claude-opus-5-5", 2000, 600) == Decimal("0.020000")
    assert ai.cost_usd("anthropic", "some-future-model", 2000, 600) is None      # unknown price: never a guess
    assert ai.llm() is None and ai.stt() is None
    monkeypatch.setenv("HISAB_LLM", "on")
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    assert ai.llm().provider == "gemini" and ai.stt().provider == "gemini"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    monkeypatch.setenv("SONIOX_API_KEY", "k")
    assert (ai.llm().provider, ai.llm().model) == ("anthropic", "claude-opus-5-5") and ai.stt().provider == "soniox"
    monkeypatch.setenv("HISAB_LLM_PROVIDER", "gemini")
    monkeypatch.setenv("HISAB_ANTHROPIC_MODEL", "claude-haiku-5-5")
    assert ai.llm().provider == "gemini" and ai.llm("anthropic").model == "claude-haiku-5-5"
    monkeypatch.setenv("HISAB_LLM", "off")
    assert ai.llm() is None


# --- HTTP: uploads, confirmation, issues, manual voucher, actor --------------------------------------

@pytest.fixture
def client(conn, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", conn.info.dsn)
    with TestClient(api.app) as c:
        yield c


def test_http_voice_capture_flags_and_actor(conn, org, client, fake_stt, fake_llm):
    o = oid(org)
    accountant = str(org["users"]["accountant"]["id"])
    fake_stt("৫ হাজার বিক্রি ক্যাশে আর ভ্যান ভাড়া ৬০০")
    fake_llm(extraction(tx_json(), tx_json(transaction_type="expense", amount="600", expense_category="transport")),
             extraction(tx_json()))
    r = client.post(f"/api/orgs/{o}/capture/voice", files={"file": ("clip.webm", WEBM + b"h", "audio/webm")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["drafts"]) == 2 and body["source"]["transcript"].startswith("৫ হাজার")
    audio = client.get(f"/api/orgs/{o}/sources/{body['source']['id']}/file")
    assert audio.content == WEBM + b"h" and audio.headers["content-type"] == "audio/webm"
    queue = client.get(f"/api/orgs/{o}/drafts").json()
    assert queue[0]["has_file"] and queue[0]["source_kind"] == "voice" and queue[0]["source_drafts"] == 2

    sale = body["drafts"][0]["id"]
    je = client.post(f"/api/orgs/{o}/drafts/{sale}/approve").json()
    assert je["posted_by"] == accountant                                    # never anonymous
    dup = client.post(f"/api/orgs/{o}/capture", json={"text": "৫ হাজার বিক্রি ক্যাশে"}).json()["drafts"][0]
    blocked = client.post(f"/api/orgs/{o}/drafts/{dup['id']}/approve")
    assert blocked.status_code == 409 and blocked.json()["flags"][0]["code"] == "likely_duplicate"
    batch = client.post(f"/api/orgs/{o}/drafts/approve-batch", json={"ids": [dup["id"]]}).json()
    assert batch["posted"] == [] and batch["failed"][0]["needs_confirmation"]
    ok = client.post(f"/api/orgs/{o}/drafts/{dup['id']}/approve", json={"acknowledge": ["likely_duplicate"]})
    assert ok.status_code == 200
    owner = str(org["users"]["owner"]["id"])
    rej = client.post(f"/api/orgs/{o}/drafts/{body['drafts'][1]['id']}/reject", headers={"x-user-id": owner})
    assert rej.status_code == 200
    who = conn.execute("SELECT actor_id FROM audit_log WHERE entity_id = %s AND action = 'reject'", (body["drafts"][1]["id"],)).fetchone()
    assert str(who["actor_id"]) == owner
    assert client.post(f"/api/orgs/{o}/drafts/{sale}/reject", headers={"x-user-id": str(o)}).status_code == 403
    usage = client.get("/api/ai-usage").json()
    assert {(u["provider"], u["task"]) for u in usage} >= {("fake", "stt"), ("fake", "extract")}


def test_http_issue_reports_typed_and_spoken(conn, org, client, fake_stt):
    o = oid(org)
    d = client.post(f"/api/orgs/{o}/capture", json={"text": "৫০০ টাকা বিক্রি ক্যাশে"}).json()["drafts"][0]
    client.patch(f"/api/orgs/{o}/drafts/{d['id']}", json={"amount": "900"})
    je = client.post(f"/api/orgs/{o}/drafts/{d['id']}/approve").json()

    typed = client.post(f"/api/orgs/{o}/issues", json={"message": "এটা ৫০০ হওয়ার কথা", "entry_id": je["id"], "page": "/books"})
    assert typed.status_code == 200
    ctx = typed.json()["context"]
    assert ctx["entry"]["number"] == je["number"] and ctx["draft"]["proposal"]["amount"] == "500.00"
    assert ctx["draft"]["parsed"]["amount"] == "900" and ctx["source"]["text"] == "৫০০ টাকা বিক্রি ক্যাশে"
    assert [a["action"] for a in ctx["audit"]] == ["capture", "edit", "approve"] and ctx["page"] == "/books"

    fake_stt("এই ভাউচারে ভুল একাউন্ট ধরেছে")
    spoken = client.post(f"/api/orgs/{o}/issues/voice", files={"file": ("r.webm", WEBM + b"r", "audio/webm")},
                         data={"draft_id": d["id"], "page": "/review"})
    assert spoken.status_code == 200 and spoken.json()["message"] == "এই ভাউচারে ভুল একাউন্ট ধরেছে"
    clip = client.get(f"/api/orgs/{o}/sources/{spoken.json()['report_source_id']}/file")
    assert clip.content == WEBM + b"r"
    fake_stt(None, error="down")
    silent = client.post(f"/api/orgs/{o}/issues/voice", files={"file": ("r.webm", WEBM + b"s", "audio/webm")})
    assert silent.status_code == 200 and silent.json()["context"]["transcribed"] is False    # the clip is still logged

    # a refused request is logged by the system on its own
    bad = client.post(f"/api/orgs/{o}/journal/{je['id']}/reverse", json={"on": "2020-01-01"})
    assert bad.status_code == 400
    listed = client.get(f"/api/orgs/{o}/issues").json()
    kinds = [(i["kind"], i["stage"]) for i in listed]
    assert ("system_error", "post") in kinds and kinds.count(("user_report", "ui")) == 3
    refused = next(i for i in listed if i["kind"] == "system_error" and i["stage"] == "post")
    assert "before the entry it reverses" in refused["message"] and refused["context"]["entry"]["number"] == je["number"]
    assert len(client.get("/api/issues").json()) >= len(listed)
    done = client.post(f"/api/issues/{typed.json()['id']}/resolve", json={"resolution": "amount edited by reviewer"})
    assert done.json()["status"] == "resolved" and len(client.get(f"/api/orgs/{o}/issues").json()) == len(listed) - 1
    assert issues.main([]) == 0


def test_http_manual_voucher(conn, org, client):
    o = oid(org)
    acc = {a["role"]: a["id"] for a in client.get(f"/api/orgs/{o}/accounts").json() if a["role"]}
    ok = client.post(f"/api/orgs/{o}/journal", json={"entry_date": "2026-11-10", "memo": "Salary accrued for October", "lines": [
        {"account_id": acc["expense:salary"], "debit": "18000"},
        {"account_id": acc["ap"], "credit": "18000", "party": "Staff"}]})
    assert ok.status_code == 200 and ok.json()["transaction_type"] == "manual" and ok.json()["posted_by"]
    bad = client.post(f"/api/orgs/{o}/journal", json={"entry_date": "2026-11-10", "memo": "Unbalanced", "lines": [
        {"account_id": acc["cash"], "debit": "100"}, {"account_id": acc["sales"], "credit": "90"}]})
    assert bad.status_code == 400 and "does not balance" in bad.json()["detail"]
    assert checks.run_all(conn, o, T)["errors"] == 0
