from datetime import date
from decimal import Decimal

import pytest

from hisab import capture, reports
from hisab.ledger import LedgerError

T = date(2026, 11, 10)


def oid(org):
    return org["organization"]["id"]


def cap(conn, org, text):
    return capture.capture(conn, oid(org), text, today=T, use_llm=False)


def test_sale_ready_and_posts(conn, org):
    d = cap(conn, org, "আজকে ২৫ হাজার টাকার সবজি বিক্রি করেছি। বিক্রির টাকা বিকাশে পেয়েছি।")
    assert d["status"] == "ready_for_review"
    je = capture.approve(conn, oid(org), d["id"])
    assert je["source_draft_id"] == d["id"]
    with pytest.raises(LedgerError, match="already posted"):
        capture.approve(conn, oid(org), d["id"])


def test_clarify_then_post_supplier_payment(conn, org):
    d = cap(conn, org, "আজ রহিমকে ২০ হাজার টাকা দিলাম, আগের মাল কেনার বাকি টাকা।")
    assert d["status"] == "needs_clarification"
    with pytest.raises(LedgerError, match="still needs"):
        capture.approve(conn, oid(org), d["id"])
    d = capture.answer(conn, oid(org), d["id"], "payment_method", "bank")
    assert d["status"] == "ready_for_review"
    je = capture.approve(conn, oid(org), d["id"])
    ap = next(l for l in je["lines"] if l["account_code"] == "2100")
    assert ap["party_name"] == "রহিম" and ap["debit"] == Decimal("20000.00")


def test_duplicate_is_flagged(conn, org):
    d1 = cap(conn, org, "৫০০ টাকা বিক্রি ক্যাশে")
    assert d1["parsed"]["flags"] == []
    d2 = cap(conn, org, "৫০০ টাকা বিক্রি ক্যাশে")
    flag = next(f for f in d2["parsed"]["flags"] if f["code"] == "likely_duplicate")
    assert flag["level"] == "block" and flag["detail"]["matches"][0]["draft_id"] == str(d1["id"])


def test_books_tie_out(conn, org):
    o = oid(org)
    for text in ["মূলধন ৫ লাখ টাকা ব্যাংকে দিলাম", "রহিম থেকে ৫০ হাজার টাকার মাল বাকিতে কিনলাম",
                 "৩০ হাজার টাকা বিক্রি ক্যাশে", "সুমনের কাছে ৮ হাজার টাকা বাকিতে বিক্রি",
                 "দোকান ভাড়া ১০ হাজার ক্যাশে দিলাম", "ব্যাংক থেকে ২০ হাজার তুললাম"]:
        d = cap(conn, org, text)
        assert d["status"] == "ready_for_review", (text, d["parsed"]["missing"])
        capture.approve(conn, o, d["id"])
    tb = reports.trial_balance(conn, o, T)
    assert tb["balanced"]
    bs = reports.balance_sheet(conn, o, T)
    assert bs["balanced"]
    pl = reports.profit_and_loss(conn, o, date(2026, 11, 1), T)
    assert pl["total_income"] == Decimal(38000) and pl["net_profit"] == Decimal(38000 - 50000 - 10000)
    dash = reports.dashboard(conn, o, T)
    assert dash["cash"] == Decimal(30000 - 10000 + 20000) and dash["bank"] == Decimal(480000)
    assert dash["receivables"] == Decimal(8000) and dash["payables"] == Decimal(50000)
    parties = {p["name"]: p for p in reports.party_balances(conn, o)}
    assert parties["সুমন"]["receivable"] == 8000 and parties["রহিম"]["payable"] == 50000
    cash_id = next(r["id"] for r in tb["rows"] if r["role"] == "cash")
    led = reports.account_ledger(conn, o, cash_id)
    assert led["closing"] == Decimal(40000)
