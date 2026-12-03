"""Accounting calculation scenarios.

Each scenario posts transactions through the real workflow (draft -> template -> ledger)
and compares every report with numbers worked out by hand. `assert_clean` then runs
the integrity checks, so each scenario also proves the checks pass on good books.
"""
import random
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

import psycopg
import pytest

from hisab import adjust, capture, checks, ledger, reports
from hisab.coa import create_organization
from hisab.ledger import Entry, LedgerError, Line
from hisab.vouchers import ParsedDraft, complete

T = date(2026, 11, 10)
FY_START, FY_END = date(2026, 7, 1), date(2027, 6, 30)


def oid(org):
    return org["organization"]["id"]


def tx(conn, o, transaction_type, amount, method=None, party=None, category=None, transfer_to=None, on=T):
    """Capture, fill and approve one transaction. Returns the journal entry."""
    d = capture.capture(conn, o, f"test {transaction_type} {amount}", today=on, use_llm=False)
    patch = {"transaction_type": transaction_type, "amount": str(amount), "payment_method": method,
             "party": party, "expense_category": category, "transfer_to": transfer_to, "entry_date": on.isoformat()}
    d = capture.edit(conn, o, d["id"], patch)
    assert d["status"] == "ready_for_review", d["parsed"]["missing"]
    return capture.approve(conn, o, d["id"], acknowledge="all")    # the test is the person confirming any flag


def bal(conn, o, as_of=None) -> dict:
    """Signed balance per account role (debit-normal for assets/expenses, credit-normal otherwise)."""
    return defaultdict(Decimal, {r["role"]: r["balance"] for r in reports.trial_balance(conn, o, as_of)["rows"]})


def assert_clean(conn, o, warnings_ok=()):
    out = checks.run_all(conn, o, T)
    bad = [(r["code"], r["message"], r["items"]) for r in out["checks"]
           if not r["ok"] and r["code"] not in warnings_ok]
    assert not bad, bad
    return out


def M(v):
    return Decimal(str(v))


# --- Templates: which accounts each kind of transaction hits -------------------------------

@pytest.mark.parametrize("kind,method,extra,debit,credit", [
    ("sale", "cash", {}, "cash", "sales"),
    ("sale", "bkash", {}, "bkash", "sales"),
    ("sale", "credit", {"party": "Suman"}, "ar", "sales"),
    ("purchase", "nagad", {}, "purchases", "nagad"),
    ("purchase", "credit", {"party": "Karim"}, "purchases", "ap"),
    ("expense", "bank", {"expense_category": "rent"}, "expense:rent", "bank"),
    ("expense", "credit", {"expense_category": "repairs", "party": "Mistri"}, "expense:repairs", "ap"),
    ("expense", "cash", {"expense_category": "made-up"}, "expense:misc", "cash"),
    ("receipt", "rocket", {"party": "Suman"}, "rocket", "ar"),
    ("payment", "bank", {"party": "Karim"}, "ap", "bank"),
    ("capital", "bank", {}, "bank", "capital"),
    ("drawing", "cash", {}, "drawings", "cash"),
    ("other_income", "bkash", {}, "bkash", "other_income"),
    ("transfer", "cash", {"transfer_to": "bank"}, "bank", "cash"),
])
def test_template_debits_and_credits(kind, method, extra, debit, credit):
    d = complete(ParsedDraft(transaction_type=kind, amount=M(1250.50), payment_method=method, entry_date=T, **extra))
    assert d.missing == []
    assert [(l.role, l.debit, l.credit) for l in d.lines] == [(debit, M(1250.50), 0), (credit, 0, M(1250.50))]


@pytest.mark.parametrize("patch,missing", [
    ({"transaction_type": "transfer", "payment_method": "cash", "transfer_to": "cash"}, "transfer_to"),
    ({"transaction_type": "transfer", "payment_method": "credit", "transfer_to": "bank"}, "payment_method"),
    ({"transaction_type": "transfer", "payment_method": "cash", "transfer_to": "credit"}, "transfer_to"),
    ({"transaction_type": "receipt", "payment_method": "credit", "party": "Suman"}, "payment_method"),
    ({"transaction_type": "sale", "payment_method": "credit"}, "party"),
    ({"transaction_type": "sale", "payment_method": "cash", "amount": "0"}, "amount"),
    ({"transaction_type": "sale", "payment_method": "cash", "amount": "-50"}, "amount"),
])
def test_incomplete_or_impossible_drafts_ask_instead_of_posting(patch, missing):
    d = complete(ParsedDraft(**{"amount": M(500), "entry_date": T, **patch}))
    assert missing in d.missing and d.lines == []


# --- A month in a grocery shop -------------------------------------------------------------

def test_month_of_trading_reports_match_hand_calculation(conn, org):
    o = oid(org)
    tx(conn, o, "capital", 100000, "bank", on=date(2026, 11, 1))
    tx(conn, o, "transfer", 20000, "bank", transfer_to="cash", on=date(2026, 11, 1))
    tx(conn, o, "purchase", 40000, "credit", party="Karim Traders", on=date(2026, 11, 2))
    tx(conn, o, "sale", 15000, "cash", on=date(2026, 11, 3))
    tx(conn, o, "sale", 8000, "bkash", on=date(2026, 11, 4))
    tx(conn, o, "sale", 5000, "credit", party="Suman", on=date(2026, 11, 5))
    tx(conn, o, "receipt", 3000, "bkash", party="Suman", on=date(2026, 11, 6))
    tx(conn, o, "payment", 25000, "bank", party="Karim Traders", on=date(2026, 11, 7))
    tx(conn, o, "expense", 10000, "cash", category="rent", on=date(2026, 11, 8))
    tx(conn, o, "expense", 450, "bkash", category="charges", on=date(2026, 11, 8))
    tx(conn, o, "drawing", 2000, "cash", on=date(2026, 11, 9))
    adjust.stock_count(conn, o, date(2026, 11, 9), 12000)   # rice and dal still on the shelf

    b = bal(conn, o)
    assert b["bank"] == 100000 - 20000 - 25000 == 55000
    assert b["cash"] == 20000 + 15000 - 10000 - 2000 == 23000
    assert b["bkash"] == 8000 + 3000 - 450 == 10550
    assert b["ar"] == 5000 - 3000 == 2000
    assert b["ap"] == 40000 - 25000 == 15000
    assert b["sales"] == 28000 and b["purchases"] == 40000
    assert b["drawings"] == -2000            # drawings carry a debit balance inside equity
    assert b["inventory"] == 12000

    pl = reports.profit_and_loss(conn, o, date(2026, 11, 1), date(2026, 11, 30))
    assert pl["total_revenue"] == 28000
    assert pl["total_cost_of_sales"] == 40000 - 12000 == 28000   # bought 40k, 12k still in stock
    assert pl["gross_profit"] == 0
    assert pl["total_operating_expenses"] == 10000 + 450
    assert pl["net_profit"] == 0 - 10450 == -10450              # drawings are not an expense
    assert not pl["stock_count_needed"]

    bs = reports.balance_sheet(conn, o, T)
    assert bs["total_assets"] == 55000 + 23000 + 10550 + 2000 + 12000 == 102550
    assert bs["total_liabilities"] == 15000
    assert bs["total_equity"] == 100000 - 2000 - 10450 == 87550
    assert bs["balanced"]

    parties = {p["name"]: p for p in reports.party_balances(conn, o)}
    assert parties["Suman"]["receivable"] == 2000 and parties["Karim Traders"]["payable"] == 15000

    dash = reports.dashboard(conn, o, T)
    assert dash["cash"] == 23000 and dash["bank"] == 55000 and dash["mfs"] == 10550
    assert dash["sales_month"] == 28000 and dash["profit_month"] == -10450
    assert dash["expenses_month"] == 28000 + 10450
    assert_clean(conn, o)


def test_owner_capital_and_drawings_never_touch_profit(conn, org):
    o = oid(org)
    tx(conn, o, "capital", 500000, "bank")
    tx(conn, o, "drawing", 30000, "bank")
    tx(conn, o, "capital", 20000, "cash")
    pl = reports.profit_and_loss(conn, o, FY_START, FY_END)
    assert pl["net_profit"] == 0 and pl["income"] == [] and pl["expenses"] == []
    bs = reports.balance_sheet(conn, o, T)
    assert bs["total_equity"] == 500000 + 20000 - 30000 == bs["total_assets"]
    assert_clean(conn, o)


def test_transfers_move_money_without_changing_totals_or_profit(conn, org):
    o = oid(org)
    tx(conn, o, "capital", 100000, "bank")
    total = lambda b: sum(b[r] for r in ("cash", "bank", "bkash", "nagad", "rocket"))
    before = total(bal(conn, o))
    tx(conn, o, "transfer", 30000, "bank", transfer_to="cash")
    tx(conn, o, "transfer", 12000, "cash", transfer_to="bkash")
    tx(conn, o, "transfer", 5000, "bkash", transfer_to="nagad")
    b = bal(conn, o)
    assert (b["bank"], b["cash"], b["bkash"], b["nagad"]) == (70000, 18000, 7000, 5000)
    assert total(b) == before == 100000
    assert reports.profit_and_loss(conn, o, FY_START, FY_END)["net_profit"] == 0
    assert_clean(conn, o)


def test_expense_on_credit_creates_a_payable(conn, org):
    o = oid(org)
    tx(conn, o, "capital", 10000, "cash")
    tx(conn, o, "expense", 3500, "credit", party="Mistri Shop", category="repairs")
    b = bal(conn, o)
    assert b["ap"] == 3500 and b["expense:repairs"] == 3500 and b["cash"] == 10000
    tx(conn, o, "payment", 3500, "cash", party="Mistri Shop")
    b = bal(conn, o)
    assert b["ap"] == 0 and b["cash"] == 6500
    assert_clean(conn, o)


def test_compound_and_vat_entries(conn, org):
    """Entries with more than two lines: split payment, and a sale with output VAT."""
    o = oid(org)
    suman = conn.execute("INSERT INTO parties (organization_id, name, kind) VALUES (%s, 'Suman', 'customer') RETURNING id",
                         (o,)).fetchone()["id"]
    ledger.post(conn, o, Entry(T, "sale", [Line(role="cash", debit=600), Line(role="ar", debit=400, party_id=suman),
                                           Line(role="sales", credit=1000)]))
    ledger.post(conn, o, Entry(T, "sale", [Line(role="bkash", debit=1150), Line(role="sales", credit=1000),
                                           Line(role="vat_payable", credit=150)]))
    b = bal(conn, o)
    assert b["sales"] == 2000 and b["vat_payable"] == 150 and b["ar"] == 400
    assert reports.profit_and_loss(conn, o, T, T)["net_profit"] == 2000   # VAT is not income
    assert reports.balance_sheet(conn, o, T)["balanced"]
    assert_clean(conn, o)


# --- Reversals and periods -----------------------------------------------------------------

def test_reversal_in_same_month_cancels_everything(conn, org):
    o = oid(org)
    tx(conn, o, "capital", 5000, "cash")
    je = tx(conn, o, "sale", 7000, "credit", party="Rina")
    ledger.reverse(conn, o, je["id"], T)
    b = bal(conn, o)
    assert b["sales"] == 0 and b["ar"] == 0 and b["cash"] == 5000
    assert {p["name"]: p["receivable"] for p in reports.party_balances(conn, o)}["Rina"] == 0
    assert reports.profit_and_loss(conn, o, date(2026, 11, 1), T)["net_profit"] == 0
    assert_clean(conn, o)


def test_reversal_in_later_month_keeps_original_month_intact(conn, org):
    o = oid(org)
    je = tx(conn, o, "sale", 9000, "cash", on=date(2026, 10, 15))
    ledger.reverse(conn, o, je["id"], date(2026, 11, 2))
    october = reports.profit_and_loss(conn, o, date(2026, 10, 1), date(2026, 10, 31))
    november = reports.profit_and_loss(conn, o, date(2026, 11, 1), date(2026, 11, 30))
    assert october["net_profit"] == 9000 and november["net_profit"] == -9000
    assert reports.profit_and_loss(conn, o, FY_START, FY_END)["net_profit"] == 0
    assert bal(conn, o, date(2026, 10, 31))["cash"] == 9000 and bal(conn, o)["cash"] == 0
    assert_clean(conn, o)


def test_reversal_dated_before_original_is_refused(conn, org):
    o = oid(org)
    je = tx(conn, o, "sale", 100, "cash", on=date(2026, 11, 5))
    with pytest.raises(LedgerError, match="before the entry it reverses"):
        ledger.reverse(conn, o, je["id"], date(2026, 11, 1))
    # The database refuses it too, for anything that bypasses the engine.
    with pytest.raises(psycopg.errors.RaiseException, match="before the entry it reverses"):
        with conn.transaction():
            conn.execute("INSERT INTO journal_entries (organization_id, entry_date, transaction_type, reverses_id) "
                         "VALUES (%s, %s, 'reversal', %s)", (o, date(2026, 11, 1), je["id"]))
    assert_clean(conn, o)


def test_fiscal_year_boundary(conn, org):
    """Bangladesh fiscal year runs July to June; profit belongs to the year it was earned."""
    o = oid(org)
    conn.execute("INSERT INTO fiscal_periods (organization_id, starts_on, ends_on) VALUES (%s, '2025-07-01', '2026-06-30')",
                 (o,))
    tx(conn, o, "sale", 11000, "cash", on=date(2026, 6, 30))
    tx(conn, o, "expense", 1000, "cash", category="transport", on=date(2026, 6, 30))
    tx(conn, o, "sale", 4000, "cash", on=date(2026, 7, 1))
    last = reports.profit_and_loss(conn, o, date(2025, 7, 1), date(2026, 6, 30))
    this = reports.profit_and_loss(conn, o, FY_START, FY_END)
    assert last["net_profit"] == 10000 and this["net_profit"] == 4000
    year_end = reports.balance_sheet(conn, o, date(2026, 6, 30))
    assert year_end["total_assets"] == 10000 and year_end["current_profit"] == 10000 and year_end["balanced"]
    now = reports.balance_sheet(conn, o, T)
    assert now["current_profit"] == 4000 and now["prior_unclosed_profit"] == 10000 and now["balanced"]
    assert_clean(conn, o)


def test_closed_period_blocks_backdated_posting(conn, org):
    o = oid(org)
    conn.execute("INSERT INTO fiscal_periods (organization_id, starts_on, ends_on, is_closed) "
                 "VALUES (%s, '2025-07-01', '2026-06-30', true)", (o,))
    with pytest.raises(LedgerError, match="closed"):
        tx(conn, o, "sale", 500, "cash", on=date(2026, 6, 15))
    assert bal(conn, o)["sales"] == 0


def test_cutoff_dates_and_opening_balances(conn, org):
    o = oid(org)
    tx(conn, o, "sale", 1000, "cash", on=date(2026, 11, 1))
    tx(conn, o, "sale", 2000, "cash", on=date(2026, 11, 5))
    tx(conn, o, "expense", 300, "cash", category="misc", on=date(2026, 11, 8))
    tx(conn, o, "sale", 4000, "cash", on=T)
    assert bal(conn, o, date(2026, 11, 4))["cash"] == 1000
    assert bal(conn, o, date(2026, 11, 8))["cash"] == 2700
    cash = next(r["id"] for r in reports.trial_balance(conn, o)["rows"] if r["role"] == "cash")
    led = reports.account_ledger(conn, o, cash, date(2026, 11, 5), date(2026, 11, 8))
    assert led["opening"] == 1000 and [l["balance"] for l in led["lines"]] == [3000, 2700] and led["closing"] == 2700
    dash = reports.dashboard(conn, o, T)
    assert dash["sales_today"] == 4000
    week = {w["date"]: w["sales"] for w in dash["sales_week"]}
    assert week[date(2026, 11, 5)] == 2000 and week[T] == 4000 and date(2026, 11, 1) not in week
    assert_clean(conn, o)


# --- Precision and size ---------------------------------------------------------------------

def test_paisa_add_up_exactly(conn, org):
    o = oid(org)
    for _ in range(3):
        tx(conn, o, "sale", "33.33", "cash")
    tx(conn, o, "sale", "0.01", "cash")
    tx(conn, o, "sale", "0.10", "bkash")
    tx(conn, o, "sale", "0.20", "bkash")
    b = bal(conn, o)
    assert b["cash"] == M("100.00") and b["bkash"] == M("0.30") and b["sales"] == M("100.30")
    assert_clean(conn, o)


def test_more_than_two_decimals_is_refused(conn, org):
    o = oid(org)
    d = capture.capture(conn, o, "x", today=T, use_llm=False)
    d = capture.edit(conn, o, d["id"], {"transaction_type": "sale", "amount": "10.005", "payment_method": "cash"})
    assert d["status"] == "needs_clarification" and "amount" in d["parsed"]["missing"]
    with pytest.raises(LedgerError, match="still needs: amount"):
        capture.approve(conn, o, d["id"])
    with pytest.raises(LedgerError, match="2 decimal"):
        ledger.post(conn, o, Entry(T, "sale", [Line(role="cash", debit="10.005"), Line(role="sales", credit="10.005")]))
    assert bal(conn, o)["cash"] == 0


def test_crore_scale_amounts(conn, org):
    o = oid(org)
    tx(conn, o, "capital", "1000000000.00", "bank")          # ১০০ কোটি
    tx(conn, o, "purchase", "999999999.99", "bank")
    tx(conn, o, "sale", "1234567890.12", "credit", party="Wholesale Buyer")
    b = bal(conn, o)
    assert b["bank"] == M("0.01") and b["ar"] == M("1234567890.12")
    pl = reports.profit_and_loss(conn, o, FY_START, FY_END)
    assert pl["net_profit"] == M("1234567890.12") - M("999999999.99")
    assert_clean(conn, o, warnings_ok=("stock_counted",))


# --- Parties, isolation, warnings -----------------------------------------------------------

def test_party_balances_across_many_customers(conn, org):
    o = oid(org)
    for name, sold, paid in [("Suman", 5000, 2000), ("Rina", 1200, 1200), ("Jamal", 800, 0)]:
        tx(conn, o, "sale", sold, "credit", party=name)
        if paid:
            tx(conn, o, "receipt", paid, "cash", party=name)
    dues = {p["name"]: p["receivable"] for p in reports.party_balances(conn, o)}
    assert dues == {"Suman": 3000, "Rina": 0, "Jamal": 800}
    assert bal(conn, o)["ar"] == sum(dues.values()) == 3800
    assert_clean(conn, o)


def test_party_names_match_case_insensitively(conn, org):
    o = oid(org)
    tx(conn, o, "sale", 500, "credit", party="Karim")
    tx(conn, o, "receipt", 200, "cash", party="karim")
    assert [(p["name"], p["receivable"]) for p in reports.party_balances(conn, o)] == [("Karim", 300)]


def test_organizations_never_see_each_other(conn, org):
    o = oid(org)
    other = oid(create_organization(conn, "Other Shop", today=T))
    tx(conn, o, "sale", 1000, "cash")
    tx(conn, other, "sale", 999999, "cash")
    tx(conn, other, "sale", 50, "credit", party="Shared Name")
    assert bal(conn, o)["sales"] == 1000
    assert reports.party_balances(conn, o) == []
    assert len(reports.journal(conn, o)) == 1
    assert reports.dashboard(conn, o, T)["cash"] == 1000
    assert_clean(conn, o)
    assert_clean(conn, other)


def test_warnings_for_negative_cash_overpaid_customer_and_future_date(conn, org):
    o = oid(org)
    tx(conn, o, "expense", 500, "cash", category="misc", on=date(2026, 11, 2))   # cash goes to -500
    tx(conn, o, "sale", 300, "credit", party="Suman")
    tx(conn, o, "receipt", 1000, "cash", party="Suman")                          # pays 700 more than owed
    tx(conn, o, "sale", 100, "cash", on=T + timedelta(days=3))
    out = checks.run_all(conn, o, T)
    failing = {r["code"]: r for r in out["checks"] if not r["ok"]}
    assert set(failing) == {"money_not_negative", "party_advances", "future_dated"}
    assert out["ok"] and out["errors"] == 0 and out["warnings"] == 3
    assert failing["money_not_negative"]["items"][0]["first_negative_on"] == date(2026, 11, 2)
    assert failing["party_advances"]["items"][0]["amount"] == 700


# --- The checks catch broken books ---------------------------------------------------------

def _corrupt(conn, sql: str, *params):
    """Run SQL with triggers disabled (as a buggy migration or manual DB edit could)."""
    conn.execute("SET session_replication_role = replica")
    try:
        conn.execute(sql, params)
    finally:
        conn.execute("SET session_replication_role = DEFAULT")


def _failing(conn, o) -> set:
    return {r["code"] for r in checks.run_all(conn, o, T)["checks"] if not r["ok"]}


@pytest.fixture
def scratch(conn):
    """A throwaway transaction: corruption tests roll back so other tests see clean data."""
    with conn.transaction() as t:
        yield
        raise psycopg.Rollback(t)


def test_checks_catch_unbalanced_entry(conn, org, scratch):
    o = oid(org)
    je = tx(conn, o, "sale", 1000, "cash")
    _corrupt(conn, "UPDATE journal_lines SET credit = 900 WHERE journal_entry_id = %s AND credit > 0", je["id"])
    failing = _failing(conn, o)
    assert {"entries_balanced", "trial_balance", "accounting_equation"} <= failing


def test_checks_catch_line_in_wrong_organization(conn, org, scratch):
    o = oid(org)
    other = oid(create_organization(conn, "Other Shop", today=T))
    je = tx(conn, o, "sale", 1000, "cash")
    _corrupt(conn, """UPDATE journal_lines SET account_id = (SELECT id FROM accounts WHERE organization_id = %s AND role = 'cash')
                       WHERE journal_entry_id = %s AND debit > 0""", other, je["id"])
    assert "lines_valid" in _failing(conn, o)


def test_checks_catch_ar_line_without_party(conn, org, scratch):
    o = oid(org)
    je = tx(conn, o, "sale", 1000, "credit", party="Suman")
    _corrupt(conn, "UPDATE journal_lines SET party_id = NULL WHERE journal_entry_id = %s", je["id"])
    assert "ar_subledger" in _failing(conn, o)


def test_checks_catch_draft_entry_mismatch(conn, org, scratch):
    o = oid(org)
    je = tx(conn, o, "sale", 1000, "cash")
    conn.execute("UPDATE drafts SET status = 'ready_for_review' WHERE id = %s", (je["source_draft_id"],))
    assert "drafts_linked" in _failing(conn, o)


def test_checks_catch_entry_outside_any_period(conn, org, scratch):
    o = oid(org)
    je = tx(conn, o, "sale", 1000, "cash")
    _corrupt(conn, "UPDATE journal_entries SET entry_date = '2031-01-01' WHERE id = %s", je["id"])
    assert {"entries_in_period", "profit_by_period"} <= _failing(conn, o)


def test_checks_catch_partial_reversal(conn, org, scratch):
    o = oid(org)
    je = tx(conn, o, "sale", 1000, "cash")
    rev = ledger.reverse(conn, o, je["id"], T)
    _corrupt(conn, "UPDATE journal_lines SET debit = 600 WHERE journal_entry_id = %s AND debit > 0", rev["id"])
    _corrupt(conn, "UPDATE journal_lines SET credit = 600 WHERE journal_entry_id = %s AND credit > 0", rev["id"])
    assert "reversals_mirror" in _failing(conn, o)


# --- Randomized: hundreds of transactions against an independent model ---------------------

# What each transaction does to each role, written separately from the templates.
EFFECT = {
    "sale": lambda m, a: {m: a, "sales": a},
    "purchase": lambda m, a: {"purchases": a, m: -a} if m != "ap" else {"purchases": a, "ap": a},
    "expense": lambda m, a: {"expense:transport": a, m: -a} if m != "ap" else {"expense:transport": a, "ap": a},
    "receipt": lambda m, a: {m: a, "ar": -a},
    "payment": lambda m, a: {"ap": -a, m: -a},
    "capital": lambda m, a: {m: a, "capital": a},
    "drawing": lambda m, a: {"drawings": -a, m: -a},
    "other_income": lambda m, a: {m: a, "other_income": a},
}
INCOME, EXPENSE = {"sales", "other_income"}, {"purchases", "expense:transport"}


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_random_books_match_independent_model(conn, org, seed):
    rng = random.Random(seed)
    o = oid(org)
    expected = defaultdict(Decimal)
    methods = ["cash", "bank", "bkash", "nagad", "rocket"]
    for i in range(120):
        kind = rng.choice(list(EFFECT) + ["transfer"])
        amount = Decimal(rng.randint(1, 5_000_000)) / 100
        on = T - timedelta(days=rng.randint(0, 120))
        method = rng.choice(methods + (["credit"] if kind in ("sale", "purchase", "expense") else []))
        party = f"P{rng.randint(1, 4)}" if method == "credit" or kind in ("receipt", "payment") else None
        if kind == "transfer":
            src, dst = rng.sample(methods, 2)
            tx(conn, o, "transfer", amount, src, transfer_to=dst, on=on)
            expected[src] -= amount
            expected[dst] += amount
            continue
        tx(conn, o, kind, amount, method, party=party, category="transport", on=on)
        target = {"sale": "ar"}.get(kind, "ap") if method == "credit" else method
        for role, delta in EFFECT[kind](target, amount).items():
            expected[role] += delta

    got = bal(conn, o)
    for role in set(expected) | {r for r in got if got[r]}:
        assert got[role] == expected[role], role
    pl = reports.profit_and_loss(conn, o, FY_START, FY_END)
    assert pl["net_profit"] == sum(expected[r] for r in INCOME) - sum(expected[r] for r in EXPENSE)
    out = assert_clean(conn, o, warnings_ok=("money_not_negative", "party_advances", "stock_counted"))
    assert out["entries"] == 120
