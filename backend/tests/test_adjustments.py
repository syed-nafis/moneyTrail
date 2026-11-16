"""Returns, discounts, VAT, loans, fixed assets, charges, opening balances, stock counts and year-end close.

Expected figures are worked out by hand in the comments next to each assertion.
"""
from datetime import date
from decimal import Decimal

import pytest

from hisab import adjust, capture, checks, ledger, reports, rules
from hisab.ledger import Entry, LedgerError, Line
from hisab.vouchers import ParsedDraft, complete

from test_accounting import FY_END, FY_START, T, M, assert_clean, bal, oid, tx

PRIOR_START, PRIOR_END = date(2025, 7, 1), date(2026, 6, 30)


def lines(**kw):
    d = complete(ParsedDraft(entry_date=T, **kw))
    assert d.missing == [], d.missing
    return [(l.role, l.debit, l.credit) for l in d.lines]


# --- Templates for the new transaction types and secondary amounts ---------------------------

@pytest.mark.parametrize("kw,expected", [
    (dict(transaction_type="sales_return", amount=M(800), payment_method="cash"),
     [("sales_returns", 800, 0), ("cash", 0, 800)]),
    (dict(transaction_type="sales_return", amount=M(800), payment_method="credit", party="Suman"),
     [("sales_returns", 800, 0), ("ar", 0, 800)]),
    (dict(transaction_type="purchase_return", amount=M(5000), payment_method="credit", party="Karim"),
     [("ap", 5000, 0), ("purchase_returns", 0, 5000)]),
    (dict(transaction_type="loan_received", amount=M(200000), payment_method="bank"),
     [("bank", 200000, 0), ("loan", 0, 200000)]),
    (dict(transaction_type="loan_repayment", amount=M(12000), interest=M(2000), payment_method="bank"),
     [("loan", 10000, 0), ("expense:interest", 2000, 0), ("bank", 0, 12000)]),
    (dict(transaction_type="asset_purchase", amount=M(45000), payment_method="credit", party="Walton Dealer"),
     [("fixed_assets", 45000, 0), ("ap", 0, 45000)]),
    (dict(transaction_type="vat_payment", amount=M(8000), payment_method="bank"),
     [("vat_payable", 8000, 0), ("bank", 0, 8000)]),
    # customer settles a 10,000 due with 9,500 cash and a 500 discount
    (dict(transaction_type="receipt", amount=M(9500), discount=M(500), payment_method="cash", party="Suman"),
     [("cash", 9500, 0), ("discount_allowed", 500, 0), ("ar", 0, 10000)]),
    # we settle a 20,000 due with 19,600 and get 400 off
    (dict(transaction_type="payment", amount=M(19600), discount=M(400), payment_method="bank", party="Karim"),
     [("ap", 20000, 0), ("bank", 0, 19600), ("discount_received", 0, 400)]),
    # VAT-inclusive sale: 1,150 = 1,000 sales + 150 VAT
    (dict(transaction_type="sale", amount=M(1150), vat=M(150), payment_method="bkash"),
     [("bkash", 1150, 0), ("sales", 0, 1000), ("vat_payable", 0, 150)]),
    # bKash cash-out of 5,000 with an 92.50 charge taken from the wallet
    (dict(transaction_type="transfer", amount=M(5000), fee=M("92.50"), payment_method="bkash", transfer_to="cash"),
     [("cash", 5000, 0), ("bkash", 0, 5000), ("expense:charges", M("92.50"), 0), ("bkash", 0, M("92.50"))]),
])
def test_new_templates(kw, expected):
    assert lines(**kw) == expected


@pytest.mark.parametrize("kw,missing", [
    (dict(transaction_type="sale", amount=M(100), vat=M(100), payment_method="cash"), "vat"),
    (dict(transaction_type="loan_repayment", amount=M(100), interest=M(150), payment_method="cash"), "interest"),
    (dict(transaction_type="sale", amount=M(100), vat=M("1.005"), payment_method="cash"), "vat"),
    (dict(transaction_type="sales_return", amount=M(100), payment_method="credit"), "party"),
    (dict(transaction_type="loan_received", amount=M(100), payment_method="credit"), "payment_method"),
])
def test_impossible_secondary_amounts_ask(kw, missing):
    assert missing in complete(ParsedDraft(entry_date=T, **kw)).missing


def test_secondary_amounts_that_do_not_apply_are_dropped():
    d = complete(ParsedDraft(entry_date=T, transaction_type="sale", amount=M(100), payment_method="cash",
                             discount=M(10), interest=M(5)))
    assert d.discount is None and d.interest is None and len(d.lines) == 2
    d = complete(ParsedDraft(entry_date=T, transaction_type="sale", amount=M(100), payment_method="credit",
                             party="Suman", fee=M(5)))
    assert d.fee is None   # nothing left a money account, so nothing to charge


# --- Rule parser for the new sentences --------------------------------------------------------

@pytest.mark.parametrize("text,typ,method,extra", [
    ("সুমন আগের বাকি ৯৫০০ টাকা দিল, ৫০০ টাকা ছাড় দিলাম, ক্যাশে", "receipt", "cash", {"discount": 500}),
    ("করিম ট্রেডার্সকে আগের বাকি ১৯৬০০ টাকা ব্যাংক থেকে দিলাম, ৪০০ টাকা ছাড় পেলাম", "payment", "bank", {"discount": 400}),
    ("১১৫০ টাকা বিক্রি ক্যাশে, ভ্যাট ১৫০", "sale", "cash", {"vat": 150}),
    ("২৩০০ টাকা বিক্রি বিকাশে, ১৫% ভ্যাট সহ", "sale", "bkash", {"vat": 300}),
    ("ব্যাংক থেকে ২ লাখ টাকা লোন নিলাম", "loan_received", "bank", {}),
    ("ব্যাংক লোনের কিস্তি ১২ হাজার টাকা দিলাম, এর মধ্যে সুদ ২ হাজার", "loan_repayment", "bank", {"interest": 2000}),
    ("কাস্টমার ১৫০০ টাকার মাল ফেরত দিল, ক্যাশে টাকা ফেরত দিলাম", "sales_return", "cash", {}),
    ("করিম ট্রেডার্সকে ৫ হাজার টাকার পচা আলু ফেরত দিলাম, বাকি থেকে বাদ", "purchase_return", "credit", {}),
    ("৪৫ হাজার টাকা দিয়ে নতুন ফ্রিজ কিনলাম ব্যাংক থেকে", "asset_purchase", "bank", {}),
    ("ভ্যাট ৮ হাজার টাকা ব্যাংক থেকে জমা দিলাম", "vat_payment", "bank", {}),
    ("বিকাশ থেকে ৫০০০ টাকা ক্যাশ আউট করলাম, চার্জ ৯২ টাকা", "transfer", "bkash", {"fee": 92}),
    ("ফ্রিজ মেরামত ১৫০০ টাকা ক্যাশে", "expense", "cash", {}),
])
def test_rules_new_sentences(text, typ, method, extra):
    d = complete(rules.parse(text, T, ["করিম ট্রেডার্স", "সুমন"]))
    assert (d.transaction_type, d.payment_method) == (typ, method)
    for k, v in extra.items():
        assert getattr(d, k) == v, k
    assert d.missing == [], d.missing


def test_rules_percentage_is_not_the_amount():
    d = rules.parse("১৫% ভ্যাট সহ ১১৫ টাকা বিক্রি ক্যাশে", T, [])
    assert d.amount == 115 and d.vat == 15


def test_cash_out_without_charge_gets_a_reminder():
    d = rules.parse("বিকাশ থেকে ৫০০০ টাকা ক্যাশ আউট করলাম", T, [])
    assert any("চার্জ" in n for n in d.notes)


# --- The new types through the books ---------------------------------------------------------

def test_returns_discounts_and_vat_in_reports(conn, org):
    o = oid(org)
    tx(conn, o, "sale", 10000, "credit", party="Suman")
    tx(conn, o, "sales_return", 1000, "credit", party="Suman")          # owes 9,000
    capture_with = lambda **kw: _tx_extra(conn, o, **kw)
    capture_with(transaction_type="receipt", amount="8500", discount="500", payment_method="cash", party="Suman")
    tx(conn, o, "purchase", 20000, "credit", party="Karim")
    tx(conn, o, "purchase_return", 2000, "credit", party="Karim")       # owe 18,000
    capture_with(transaction_type="payment", amount="17500", discount="500", payment_method="cash", party="Karim")
    capture_with(transaction_type="sale", amount="1150", vat="150", payment_method="cash")
    adjust.stock_count(conn, o, T, 0)                                   # everything sold

    b = bal(conn, o)
    assert b["ar"] == 0 and b["ap"] == 0
    assert b["cash"] == 8500 - 17500 + 1150 == -7850
    assert b["vat_payable"] == 150
    pl = reports.profit_and_loss(conn, o, FY_START, FY_END)
    assert pl["total_revenue"] == 10000 - 1000 + 1000 == 10000            # sales less returns; VAT is not revenue
    assert pl["total_cost_of_sales"] == 20000 - 2000 == 18000
    assert pl["total_other_income"] == 500                                # discount received
    assert pl["total_operating_expenses"] == 500                          # discount allowed
    assert pl["net_profit"] == 10000 - 18000 + 500 - 500 == -8000
    assert_clean(conn, o, warnings_ok=("money_not_negative",))


def _tx_extra(conn, o, **patch):
    d = capture.capture(conn, o, "test", today=T, use_llm=False)
    d = capture.edit(conn, o, d["id"], patch)
    assert d["status"] == "ready_for_review", d["parsed"]["missing"]
    return capture.approve(conn, o, d["id"], acknowledge="all")    # the test is the person confirming any flag


def test_loan_with_interest_and_fixed_asset_with_depreciation(conn, org):
    o = oid(org)
    tx(conn, o, "loan_received", 100000, "bank", party="BRAC Bank")
    _tx_extra(conn, o, transaction_type="loan_repayment", amount="12000", interest="2000", payment_method="bank",
              party="BRAC Bank")
    tx(conn, o, "asset_purchase", 60000, "bank")
    adjust.depreciation(conn, o, T, 5000)
    b = bal(conn, o)
    assert b["loan"] == 100000 - 10000 == 90000
    assert b["bank"] == 100000 - 12000 - 60000 == 28000
    assert b["fixed_assets"] == 60000 and b["accum_depreciation"] == -5000
    pl = reports.profit_and_loss(conn, o, FY_START, FY_END)
    assert pl["net_profit"] == -(2000 + 5000)                            # interest and depreciation; principal is not expense
    bs = reports.balance_sheet(conn, o, T)
    assert bs["total_assets"] == 28000 + 60000 - 5000 == 83000
    assert bs["total_liabilities"] == 90000 and bs["balanced"]
    with pytest.raises(LedgerError, match="remaining book value"):
        adjust.depreciation(conn, o, T, 55001)
    assert_clean(conn, o)


def test_mfs_charge_reduces_wallet_and_is_an_expense(conn, org):
    o = oid(org)
    tx(conn, o, "capital", 10000, "bkash")
    _tx_extra(conn, o, transaction_type="transfer", amount="5000", fee="92.50", payment_method="bkash", transfer_to="cash")
    b = bal(conn, o)
    assert b["bkash"] == M("4907.50") and b["cash"] == 5000 and b["expense:charges"] == M("92.50")
    assert_clean(conn, o)


# --- Opening balances --------------------------------------------------------------------------

def test_opening_balances_make_capital_the_difference(conn, org):
    o = oid(org)
    on = date(2026, 11, 1)
    adjust.opening_balances(conn, o, on, [
        {"role": "cash", "amount": 20000}, {"role": "bank", "amount": 150000}, {"role": "inventory", "amount": 85000},
        {"role": "ar", "amount": 4500, "party": "Suman"}, {"role": "ar", "amount": 2000, "party": "Rina"},
        {"role": "ap", "amount": 30000, "party": "Karim"}, {"role": "loan", "amount": 50000},
    ])
    b = bal(conn, o)
    assert b["capital"] == 20000 + 150000 + 85000 + 6500 - 30000 - 50000 == 181500
    dues = {p["name"]: (p["receivable"], p["payable"]) for p in reports.party_balances(conn, o)}
    assert dues == {"Suman": (4500, 0), "Rina": (2000, 0), "Karim": (0, 30000)}
    assert reports.profit_and_loss(conn, o, FY_START, FY_END)["net_profit"] == 0
    assert reports.balance_sheet(conn, o, T)["balanced"]
    with pytest.raises(LedgerError, match="already posted"):
        adjust.opening_balances(conn, o, on, [{"role": "cash", "amount": 1}])
    assert_clean(conn, o)


@pytest.mark.parametrize("items,msg", [
    ([{"role": "sales", "amount": 100}], "cannot have an opening balance"),
    ([{"role": "ar", "amount": 100}], "party name"),
    ([{"role": "cash", "amount": -5}], "positive"),
    ([{"role": "cash", "amount": 0}], "at least one"),
])
def test_opening_balance_validation(conn, org, items, msg):
    with pytest.raises(LedgerError, match=msg):
        adjust.opening_balances(conn, oid(org), T, items)


def test_opening_balances_cannot_be_dated_after_transactions(conn, org):
    o = oid(org)
    tx(conn, o, "sale", 100, "cash", on=date(2026, 11, 2))
    with pytest.raises(LedgerError, match="on or before the first transaction"):
        adjust.opening_balances(conn, o, date(2026, 11, 5), [{"role": "cash", "amount": 100}])


def test_opening_balances_when_owing_more_than_owning(conn, org):
    o = oid(org)
    adjust.opening_balances(conn, o, T, [{"role": "cash", "amount": 1000}, {"role": "loan", "amount": 5000}])
    assert bal(conn, o)["capital"] == -4000
    assert reports.balance_sheet(conn, o, T)["balanced"]


# --- Stock counts (periodic inventory) -------------------------------------------------------

def test_cost_of_goods_sold_from_stock_counts(conn, org):
    """COGS = opening stock + purchases - purchase returns - closing stock."""
    o = oid(org)
    adjust.opening_balances(conn, o, date(2026, 10, 1), [{"role": "inventory", "amount": 50000},
                                                         {"role": "cash", "amount": 100000}])
    tx(conn, o, "purchase", 80000, "cash", on=date(2026, 10, 10))
    tx(conn, o, "sale", 70000, "cash", on=date(2026, 10, 20))
    adjust.stock_count(conn, o, date(2026, 10, 31), 75000)
    october = reports.profit_and_loss(conn, o, date(2026, 10, 1), date(2026, 10, 31))
    assert october["total_cost_of_sales"] == 50000 + 80000 - 75000 == 55000
    assert october["gross_profit"] == 70000 - 55000 == 15000

    tx(conn, o, "purchase", 10000, "cash", on=date(2026, 11, 5))
    tx(conn, o, "purchase_return", 1000, "cash", on=date(2026, 11, 6))
    tx(conn, o, "sale", 40000, "cash", on=date(2026, 11, 7))
    nov = reports.profit_and_loss(conn, o, date(2026, 11, 1), date(2026, 11, 30))
    assert nov["stock_count_needed"] and nov["last_stock_count"] == date(2026, 10, 31)
    adjust.stock_count(conn, o, T, 54000)
    nov = reports.profit_and_loss(conn, o, date(2026, 11, 1), date(2026, 11, 30))
    assert nov["total_cost_of_sales"] == 75000 + 10000 - 1000 - 54000 == 30000
    assert not nov["stock_count_needed"]
    assert bal(conn, o)["inventory"] == 54000
    assert adjust.stock_count(conn, o, T, 54000) is None                 # no change, no entry
    with pytest.raises(LedgerError, match="later stock count"):
        adjust.stock_count(conn, o, date(2026, 11, 1), 1)
    assert_clean(conn, o)


def test_stock_check_warns_until_counted(conn, org):
    o = oid(org)
    tx(conn, o, "capital", 1000, "cash")
    tx(conn, o, "purchase", 500, "cash")
    failing = {r["code"] for r in checks.run_all(conn, o, T)["checks"] if not r["ok"]}
    assert failing == {"stock_counted"}
    adjust.stock_count(conn, o, T, 200)
    assert_clean(conn, o)


# --- Advances on the balance sheet -------------------------------------------------------------

def test_advances_show_as_liability_and_asset(conn, org):
    o = oid(org)
    tx(conn, o, "capital", 50000, "cash")
    tx(conn, o, "sale", 3000, "credit", party="Suman")
    tx(conn, o, "receipt", 5000, "cash", party="Rina")         # Rina paid 5,000 before buying anything
    tx(conn, o, "payment", 7000, "cash", party="Karim")        # we paid Karim 7,000 in advance
    tx(conn, o, "purchase", 2000, "credit", party="Jamal")
    adjust.stock_count(conn, o, T, 2000)
    bs = reports.balance_sheet(conn, o, T)
    a = {r["role"]: r["balance"] for r in bs["assets"]}
    l = {r["role"]: r["balance"] for r in bs["liabilities"]}
    assert a["ar"] == 3000 and a["supplier_advances"] == 7000
    assert l["ap"] == 2000 and l["customer_advances"] == 5000
    assert bs["balanced"]
    dash = reports.dashboard(conn, o, T)
    assert dash["receivables"] == 3000 and dash["payables"] == 2000
    assert dash["customer_advances"] == 5000 and dash["supplier_advances"] == 7000


def test_advance_and_due_that_cancel_still_balance(conn, org):
    o = oid(org)
    tx(conn, o, "sale", 700, "credit", party="Suman")
    tx(conn, o, "receipt", 700, "cash", party="Rina")
    bs = reports.balance_sheet(conn, o, T)
    assert {r["role"]: r["balance"] for r in bs["assets"]}["ar"] == 700
    assert bs["balanced"]


# --- Fiscal years: open, close, reopen ---------------------------------------------------------

def test_next_fiscal_year_opens_on_first_entry(conn, org):
    o = oid(org)
    tx(conn, o, "sale", 100, "cash", on=date(2027, 7, 1))
    p = conn.execute("SELECT starts_on, ends_on FROM fiscal_periods WHERE organization_id = %s ORDER BY starts_on",
                     (o,)).fetchall()
    assert [(r["starts_on"], r["ends_on"]) for r in p] == [(FY_START, FY_END), (date(2027, 7, 1), date(2028, 6, 30))]


def _two_years(conn, o):
    conn.execute("INSERT INTO fiscal_periods (organization_id, starts_on, ends_on) VALUES (%s, %s, %s)",
                 (o, PRIOR_START, PRIOR_END))
    tx(conn, o, "capital", 100000, "bank", on=date(2025, 8, 1))
    tx(conn, o, "sale", 50000, "cash", on=date(2026, 3, 1))
    tx(conn, o, "expense", 20000, "cash", category="rent", on=date(2026, 3, 2))
    tx(conn, o, "drawing", 5000, "cash", on=date(2026, 4, 1))
    tx(conn, o, "sale", 8000, "cash", on=T)
    return conn.execute("SELECT id FROM fiscal_periods WHERE organization_id = %s AND starts_on = %s",
                        (o, PRIOR_START)).fetchone()["id"]


def test_year_end_close_moves_profit_and_drawings(conn, org):
    o = oid(org)
    prior = _two_years(conn, o)
    out = adjust.close_year(conn, o, prior)
    assert out["profit"] == 50000 - 20000 == 30000 and out["drawings_closed"] == 5000
    b = bal(conn, o)
    assert b["retained"] == 30000
    assert b["capital"] == 100000 - 5000 and b["drawings"] == 0
    assert b["sales"] == 8000 and b["expense:rent"] == 0              # only this year's figures stay open
    last_year = reports.profit_and_loss(conn, o, PRIOR_START, PRIOR_END)
    assert last_year["net_profit"] == 30000                          # P&L still reports the closed year
    bs = reports.balance_sheet(conn, o, T)
    assert bs["current_profit"] == 8000 and bs["prior_unclosed_profit"] == 0 and bs["balanced"]
    eq = {r["role"]: r["balance"] for r in bs["equity"]}
    assert eq == {"capital": 95000, "retained": 30000}
    with pytest.raises(LedgerError, match="closed"):
        tx(conn, o, "sale", 1, "cash", on=date(2026, 6, 1))
    with pytest.raises(LedgerError, match="already closed"):
        adjust.close_year(conn, o, prior)
    closing = conn.execute("SELECT closing_entry_id FROM fiscal_periods WHERE id = %s", (prior,)).fetchone()
    with pytest.raises(LedgerError, match="reopening the year"):
        ledger.reverse(conn, o, closing["closing_entry_id"], T)
    assert_clean(conn, o)


def test_reopen_year_restores_open_profit(conn, org):
    o = oid(org)
    prior = _two_years(conn, o)
    adjust.close_year(conn, o, prior)
    adjust.reopen_year(conn, o, prior)
    b = bal(conn, o)
    assert b["retained"] == 0 and b["capital"] == 100000 and b["drawings"] == -5000
    assert reports.profit_and_loss(conn, o, PRIOR_START, PRIOR_END)["net_profit"] == 30000
    bs = reports.balance_sheet(conn, o, T)
    assert bs["prior_unclosed_profit"] == 30000 and bs["balanced"]
    tx(conn, o, "sale", 1000, "cash", on=date(2026, 6, 1))           # open again for corrections
    adjust.close_year(conn, o, prior)
    assert bal(conn, o)["retained"] == 31000
    assert_clean(conn, o)


def test_close_refuses_with_pending_drafts_or_open_earlier_year(conn, org):
    o = oid(org)
    prior = _two_years(conn, o)
    d = capture.capture(conn, o, "৫০০ টাকা বিক্রি ক্যাশে", today=date(2026, 6, 15), use_llm=False)
    with pytest.raises(LedgerError, match="still waiting"):
        adjust.close_year(conn, o, prior)
    capture.reject(conn, o, d["id"])
    current = conn.execute("SELECT id FROM fiscal_periods WHERE organization_id = %s AND starts_on = %s",
                           (o, FY_START)).fetchone()["id"]
    with pytest.raises(LedgerError, match="earlier fiscal years first"):
        adjust.close_year(conn, o, current)
    adjust.close_year(conn, o, prior)
    with pytest.raises(LedgerError, match="not closed"):
        adjust.reopen_year(conn, o, current)


def test_loss_year_closes_to_negative_retained_earnings(conn, org):
    o = oid(org)
    conn.execute("INSERT INTO fiscal_periods (organization_id, starts_on, ends_on) VALUES (%s, %s, %s)",
                 (o, PRIOR_START, PRIOR_END))
    tx(conn, o, "capital", 10000, "cash", on=date(2025, 8, 1))
    tx(conn, o, "expense", 4000, "cash", category="rent", on=date(2025, 9, 1))
    prior = conn.execute("SELECT id FROM fiscal_periods WHERE organization_id = %s AND starts_on = %s",
                         (o, PRIOR_START)).fetchone()["id"]
    assert adjust.close_year(conn, o, prior)["profit"] == -4000
    assert bal(conn, o)["retained"] == -4000
    assert reports.balance_sheet(conn, o, T)["balanced"]
    assert_clean(conn, o)
