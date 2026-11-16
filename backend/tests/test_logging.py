import json
import logging
from datetime import date

from fastapi.testclient import TestClient

from hisab import api, capture, ledger
from hisab.log import JsonFormatter, event

T = date(2026, 11, 10)


def events(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == "hisab"]


def test_json_format_and_redaction():
    rec = logging.LogRecord("hisab", logging.INFO, __file__, 1, "x.happened", None, None)
    rec.fields = {"amount": 1500, "text": "৫০০ টাকা বিক্রি"}
    out = json.loads(JsonFormatter().format(rec))
    assert out["event"] == "x.happened" and out["level"] == "info" and out["amount"] == 1500
    assert out["text"] == "৫০০ টাকা বিক্রি"


def test_secrets_are_redacted(caplog):
    caplog.set_level(logging.INFO, logger="hisab")
    event("x.secret", api_key="sk-123", name="ok")
    rec = caplog.records[-1]
    assert rec.fields == {"api_key": "[redacted]", "name": "ok"}


def test_draft_lifecycle_is_logged(conn, org, caplog):
    caplog.set_level(logging.INFO, logger="hisab")
    o = org["organization"]["id"]
    d = capture.capture(conn, o, "আজ রহিমকে ২০ হাজার টাকা দিলাম, আগের মাল কেনার বাকি টাকা।", today=T, use_llm=False)
    d = capture.answer(conn, o, d["id"], "payment_method", "bank")
    je = capture.approve(conn, o, d["id"])
    ledger.reverse(conn, o, je["id"], T)
    d2 = capture.capture(conn, o, "৫০০ টাকা বিক্রি ক্যাশে", today=T, use_llm=False)
    capture.edit(conn, o, d2["id"], {"amount": "600"})
    capture.reject(conn, o, d2["id"])
    got = events(caplog)
    for name in ["parse.rules", "draft.captured", "draft.answered", "party.created", "ledger.posted",
                 "draft.approved", "ledger.reversed", "draft.edited", "draft.rejected"]:
        assert name in got, name
    posted = next(r for r in caplog.records if r.getMessage() == "ledger.posted")
    assert posted.fields["total"] == 20000 and posted.fields["transaction_type"] == "payment"


def test_rejected_posting_is_logged(conn, org, caplog):
    caplog.set_level(logging.INFO, logger="hisab")
    o = org["organization"]["id"]
    conn.execute("UPDATE fiscal_periods SET is_closed = true WHERE organization_id = %s", (o,))
    try:
        ledger.post(conn, o, ledger.Entry(T, "sale", [ledger.Line(role="cash", debit=1), ledger.Line(role="sales", credit=1)]))
    except ledger.LedgerError:
        pass
    rec = next(r for r in caplog.records if r.getMessage() == "ledger.post_rejected")
    assert rec.levelno == logging.WARNING and "closed" in rec.fields["reason"]


def test_http_requests_client_events_and_checks(conn, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="hisab")
    monkeypatch.setenv("DATABASE_URL", conn.info.dsn)
    monkeypatch.setenv("HISAB_LLM", "off")
    with TestClient(api.app) as client:
        org = client.post("/api/demo").json()
        r = client.get(f"/api/orgs/{org['id']}/checks", headers={"x-request-id": "abc123"})
        assert r.headers["x-request-id"] == "abc123"
        body = r.json()
        assert body["errors"] == 0 and len(body["checks"]) == 17
        r = client.post("/api/events", json=[
            {"name": "capture.mic_start", "page": "/capture", "session": "s1", "fields": {"lang": "bn-BD", "level": "x"}},
            {"name": "speech.error", "fields": {"error": "not-allowed"}},
        ])
        assert r.status_code == 204
        assert client.post("/api/events", json=[{"name": "Bad Name!"}]).status_code == 422
        bad = client.post(f"/api/orgs/{org['id']}/drafts/00000000-0000-0000-0000-000000000000/approve")
        assert bad.status_code == 400
    got = events(caplog)
    assert {"app.started", "http.request", "checks.run", "client.capture.mic_start", "client.speech.error",
            "request.rejected"} <= set(got)
    mic = next(r for r in caplog.records if r.getMessage() == "client.capture.mic_start")
    assert mic.fields["lang"] == "bn-BD" and mic.fields["f_level"] == "x" and mic.fields["source"] == "web"
    checks_req = next(r for r in caplog.records if r.getMessage() == "http.request" and r.fields["path"].endswith("/checks"))
    assert checks_req.fields["status"] == 200 and checks_req.fields["org_id"] == org["id"]
    err = next(r for r in caplog.records if r.getMessage() == "client.speech.error")
    assert err.levelno == logging.WARNING
