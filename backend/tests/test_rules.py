from datetime import date
from decimal import Decimal

import pytest

from hisab.rules import parse
from hisab.vouchers import complete

T = date(2026, 11, 10)


@pytest.mark.parametrize("text,typ,amount,method,party", [
    ("আজকে ২৫ হাজার টাকার সবজি বিক্রি করেছি। বিক্রির টাকা বিকাশে পেয়েছি।", "sale", 25000, "bkash", None),
    ("আজ রহিমকে ২০ হাজার টাকা দিলাম, আগের মাল কেনার বাকি টাকা।", "payment", 20000, None, "রহিম"),
    ("করিম আগের বাকি ৫০০০ টাকা বিকাশে দিয়েছে", "receipt", 5000, "bkash", None),
    ("দোকান ভাড়া ১৫ হাজার টাকা ক্যাশে দিলাম", "expense", 15000, "cash", None),
    ("কর্মচারীদের বেতন দিলাম ৪০ হাজার, ব্যাংক থেকে", "expense", 40000, "bank", None),
    ("সুমনের কাছে ৮ হাজার টাকার চাল বাকিতে বিক্রি করলাম", "sale", 8000, "credit", None),
    ("supplier rahim theke 50k er mal kinlam baki te", "purchase", 50000, "credit", "Rahim"),
    ("ব্যাংক থেকে ৫০ হাজার টাকা তুললাম", "transfer", 50000, "bank", None),
    ("cash 20000 bank e joma dilam", "transfer", 20000, "cash", None),
    ("দেড় লাখ টাকা মূলধন হিসেবে ব্যাংকে দিলাম", "capital", 150000, "bank", None),
    ("বাসার জন্য ক্যাশ থেকে ৩ হাজার নিলাম", "drawing", 3000, "cash", None),
    ("paid electricity bill 2,450 tk by bkash", "expense", 2450, "bkash", None),
    ("ভ্যান ভাড়া ৩০০ টাকা", "expense", 300, None, None),
])
def test_parse(text, typ, amount, method, party):
    d = parse(text, T)
    assert d.transaction_type == typ
    assert d.amount == Decimal(amount)
    assert d.payment_method == method
    if party:
        assert d.party == party


def test_categories():
    assert parse("ভ্যান ভাড়া ৩০০ টাকা", T).expense_category == "transport"
    assert parse("দোকান ভাড়া ১৫ হাজার", T).expense_category == "rent"


def test_yesterday():
    assert parse("গতকাল ৫০০ টাকা বিক্রি ক্যাশে", T).entry_date == date(2026, 11, 9)


def test_known_party_preferred():
    d = parse("rahim bhai ke 2000 dilam ager baki", T, known_parties=["Rahim Bhai"])
    assert d.party == "Rahim Bhai" and d.transaction_type == "payment"


def test_supplier_payment_asks_for_method_then_balances():
    d = complete(parse("আজ রহিমকে ২০ হাজার টাকা দিলাম, আগের মাল কেনার বাকি টাকা।", T))
    assert d.missing == ["payment_method"] and d.questions[0].field == "payment_method"
    assert not d.lines
    d.payment_method = "bank"
    d = complete(d)
    assert [(l.role, l.debit, l.credit, l.party) for l in d.lines] == [
        ("ap", Decimal(20000), 0, "রহিম"), ("bank", 0, Decimal(20000), None)]


def test_credit_sale_needs_party():
    d = complete(parse("৮ হাজার টাকার চাল বাকিতে বিক্রি", T))
    assert "party" in d.missing


def test_unknown_asks_type():
    d = complete(parse("৫০০ টাকা", T))
    assert d.missing[0] == "transaction_type"


def test_capital_deposit_is_capital():
    d = parse("মূলধন ৫ লাখ টাকা ব্যাংকে জমা দিলাম", T)
    assert (d.transaction_type, d.payment_method) == ("capital", "bank")


def test_receipt_leading_subject_is_party():
    d = parse("সুমন আগের বাকি ৩ হাজার টাকা বিকাশে দিয়েছে", T)
    assert (d.transaction_type, d.party) == ("receipt", "সুমন")


def test_plural_is_not_party():
    assert parse("কর্মচারীদের বেতন ৩৫ হাজার টাকা ক্যাশে দিলাম", T).party is None


def test_due_without_taka_word_is_payment():
    d = parse("রহিমকে ২০ হাজার টাকা দিলাম, আগের মাল কেনার বাকি", T)
    assert (d.transaction_type, d.party) == ("payment", "রহিম")
