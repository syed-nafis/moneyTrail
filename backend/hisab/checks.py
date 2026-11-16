"""Accounting integrity checks over an organization's books.

Each check recomputes a number by a second route and compares it with the reports,
or looks for a state the books must never be in. Errors mean the books are wrong;
warnings mean an accountant should look (negative cash, customer advances, future dates).

Run for every organization:  python -m hisab.checks
"""
import logging
import sys
import time
from collections import defaultdict
from datetime import date
from decimal import Decimal

import psycopg

from . import reports
from . import clock
from .log import event

ERROR, WARNING = "error", "warning"
FAR_FUTURE = date(9999, 12, 31)
MONEY_ROLES = ("cash", "bank", "bkash", "nagad", "rocket")
MAX_ITEMS = 20


def tk(v: Decimal) -> str:
    """Taka with Indian digit grouping: ৳12,34,567.50."""
    sign = "-" if v < 0 else ""
    whole, paisa = f"{abs(v):.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return f"{sign}৳{','.join(groups + [tail])}" + ("" if paisa == "00" else f".{paisa}")


def _result(code, title, severity, problems: list, ok_msg: str, bad_msg: str) -> dict:
    ok = not problems
    return {"code": code, "title": title, "severity": severity, "ok": ok,
            "message": ok_msg if ok else bad_msg.format(n=len(problems)), "items": problems[:MAX_ITEMS]}


def entries_balanced(conn, org_id) -> dict:
    rows = conn.execute(
        """SELECT e.number, COALESCE(SUM(l.debit), 0) AS debit, COALESCE(SUM(l.credit), 0) AS credit, count(l.id) AS lines
             FROM journal_entries e LEFT JOIN journal_lines l ON l.journal_entry_id = e.id
            WHERE e.organization_id = %s GROUP BY e.id
           HAVING COALESCE(SUM(l.debit), 0) <> COALESCE(SUM(l.credit), 0) OR COALESCE(SUM(l.debit), 0) = 0
               OR count(l.id) < 2 ORDER BY e.number""", (org_id,)).fetchall()
    return _result("entries_balanced", "Every entry balances", ERROR, rows,
                   "Debits equal credits in every journal entry.", "Entries that do not balance: {n}.")


def lines_valid(conn, org_id) -> dict:
    rows = conn.execute(
        """SELECT e.number, a.code AS account_code,
                  CASE WHEN a.organization_id <> e.organization_id THEN 'account belongs to another organization'
                       WHEN a.is_group THEN 'posted to a group account'
                       WHEN p.id IS NOT NULL AND p.organization_id <> e.organization_id THEN 'party belongs to another organization'
                       ELSE 'line must have exactly one positive side' END AS problem
             FROM journal_lines l JOIN journal_entries e ON e.id = l.journal_entry_id
             JOIN accounts a ON a.id = l.account_id LEFT JOIN parties p ON p.id = l.party_id
            WHERE e.organization_id = %s
              AND (a.organization_id <> e.organization_id OR a.is_group
                   OR (p.id IS NOT NULL AND p.organization_id <> e.organization_id)
                   OR l.debit < 0 OR l.credit < 0 OR (l.debit > 0) = (l.credit > 0))
            ORDER BY e.number""", (org_id,)).fetchall()
    return _result("lines_valid", "Every line is valid", ERROR, rows,
                   "Each line hits one of this organization's leaf accounts, on one side only.",
                   "Invalid journal lines: {n}.")


def trial_balance_balanced(conn, org_id) -> dict:
    tb = reports.trial_balance(conn, org_id, None)
    problems = [] if tb["balanced"] else [{"total_debit": tb["total_debit"], "total_credit": tb["total_credit"]}]
    return _result("trial_balance", "Trial balance balances", ERROR, problems,
                   f"Debit and credit totals are both {tk(tb['total_debit'])}.",
                   f"Trial balance is off by {tk(tb['total_debit'] - tb['total_credit'])}.")


def trial_balance_recomputed(conn, org_id) -> dict:
    """Sum raw journal lines in Python and compare with the SQL trial balance."""
    raw = defaultdict(lambda: [Decimal(0), Decimal(0)])
    for r in conn.execute(
            """SELECT l.account_id, l.debit, l.credit FROM journal_lines l
                 JOIN journal_entries e ON e.id = l.journal_entry_id WHERE e.organization_id = %s""", (org_id,)):
        raw[r["account_id"]][0] += r["debit"]
        raw[r["account_id"]][1] += r["credit"]
    tb = {r["id"]: r for r in reports.trial_balance(conn, org_id, None)["rows"]}
    problems = []
    for acc in set(raw) | set(tb):
        d, c = raw.get(acc, (Decimal(0), Decimal(0)))
        row = tb.get(acc)
        if row is None or row["debit"] != d or row["credit"] != c:
            problems.append({"account_id": acc, "lines_debit": d, "lines_credit": c,
                             "report_debit": row and row["debit"], "report_credit": row and row["credit"]})
    return _result("trial_balance_recomputed", "Trial balance matches the journal", ERROR, problems,
                   "Every account total equals the sum of its journal lines.",
                   "Accounts that differ from their journal lines: {n}.")


def accounting_equation(conn, org_id) -> dict:
    bs = reports.balance_sheet(conn, org_id, FAR_FUTURE)
    gap = bs["total_assets"] - bs["total_liabilities"] - bs["total_equity"]
    problems = [] if gap == 0 else [{"assets": bs["total_assets"], "liabilities": bs["total_liabilities"],
                                     "equity_with_profit": bs["total_equity"], "difference": gap}]
    return _result("accounting_equation", "Assets = Liabilities + Equity", ERROR, problems,
                   f"Assets {tk(bs['total_assets'])} = liabilities {tk(bs['total_liabilities'])} + equity {tk(bs['total_equity'])}.",
                   f"Balance sheet is off by {tk(gap)}.")


def profit_by_period(conn, org_id) -> dict:
    """Profit summed over fiscal periods must equal all-time profit."""
    periods = conn.execute("SELECT starts_on, ends_on FROM fiscal_periods WHERE organization_id = %s ORDER BY starts_on",
                           (org_id,)).fetchall()
    by_period = sum((reports.profit_and_loss(conn, org_id, p["starts_on"], p["ends_on"])["net_profit"] for p in periods),
                    Decimal(0))
    all_time = reports._profit(reports._balances(conn, org_id, None, FAR_FUTURE, reports.CLOSING_TYPES))
    problems = [] if by_period == all_time else [{"sum_of_periods": by_period, "all_time": all_time}]
    return _result("profit_by_period", "Period profits add up", ERROR, problems,
                   f"Profit across fiscal periods ({tk(by_period)}) equals all-time profit.",
                   "Profit across fiscal periods differs from all-time profit.")


def ledgers_match(conn, org_id) -> dict:
    """Each account ledger's running closing balance equals its trial balance figure."""
    problems = []
    for r in reports.trial_balance(conn, org_id, None)["rows"]:
        closing = reports.account_ledger(conn, org_id, r["id"])["closing"]
        if closing != r["balance"]:
            problems.append({"account": r["code"], "ledger_closing": closing, "trial_balance": r["balance"]})
    return _result("ledgers_match", "Ledgers match the trial balance", ERROR, problems,
                   "Every account ledger closes at its trial balance figure.",
                   "Ledgers that do not match the trial balance: {n}.")


def _subledger(conn, org_id, role: str, column: str, label: str) -> dict:
    control = next((r["balance"] for r in reports.trial_balance(conn, org_id, None)["rows"] if r["role"] == role),
                   Decimal(0))
    parties = sum((p[column] for p in reports.party_balances(conn, org_id)), Decimal(0))
    orphans = conn.execute(
        """SELECT e.number FROM journal_lines l JOIN journal_entries e ON e.id = l.journal_entry_id
             JOIN accounts a ON a.id = l.account_id
            WHERE e.organization_id = %s AND a.role = %s AND l.party_id IS NULL ORDER BY e.number""",
        (org_id, role)).fetchall()
    problems = []
    if control != parties:
        problems.append({"control_account": control, "sum_of_parties": parties, "difference": control - parties})
    problems += [{"entry": o["number"], "problem": f"{label} line without a party"} for o in orphans]
    return _result(f"{role}_subledger", f"{label} equals the party list", ERROR, problems,
                   f"{label} control ({tk(control)}) equals the sum of party balances.",
                   f"{label} control and party balances disagree. Problems: {{n}}.")


def drafts_linked(conn, org_id) -> dict:
    """Posted drafts have exactly one entry, for the draft's amount; entries only come from posted drafts."""
    rows = conn.execute(
        """SELECT d.id::text AS draft, NULL::bigint AS entry, 'posted draft has no journal entry' AS problem
             FROM drafts d LEFT JOIN journal_entries e ON e.source_draft_id = d.id
            WHERE d.organization_id = %(o)s AND d.status = 'posted' AND e.id IS NULL
           UNION ALL
           SELECT d.id::text, e.number, 'entry exists but draft is ' || d.status
             FROM journal_entries e JOIN drafts d ON d.id = e.source_draft_id
            WHERE e.organization_id = %(o)s AND d.status <> 'posted'
           UNION ALL
           SELECT d.id::text, e.number, 'entry total differs from the approved draft'
             FROM journal_entries e JOIN drafts d ON d.id = e.source_draft_id
             JOIN journal_lines l ON l.journal_entry_id = e.id
            WHERE e.organization_id = %(o)s
            GROUP BY d.id, e.number, d.parsed
           HAVING SUM(l.debit) <> (SELECT COALESCE(SUM((x->>'debit')::numeric), 0)
                                     FROM jsonb_array_elements(d.parsed->'lines') x)""", {"o": org_id}).fetchall()
    return _result("drafts_linked", "Drafts and entries match", ERROR, rows,
                   "Every posted draft has one entry, for the lines that were approved.",
                   "Drafts and entries that do not match: {n}.")


def reversals_mirror(conn, org_id) -> dict:
    rows = conn.execute(
        """SELECT r.number AS reversal, o.number AS original, x.account_id, x.net
             FROM journal_entries r JOIN journal_entries o ON o.id = r.reverses_id
             JOIN LATERAL (SELECT l.account_id, l.party_id, SUM(l.debit - l.credit) AS net
                             FROM journal_lines l WHERE l.journal_entry_id IN (r.id, o.id)
                            GROUP BY l.account_id, l.party_id HAVING SUM(l.debit - l.credit) <> 0) x ON true
            WHERE r.organization_id = %s
           UNION ALL
           SELECT r.number, o.number, NULL, NULL FROM journal_entries r JOIN journal_entries o ON o.id = r.reverses_id
            WHERE r.organization_id = %s AND r.entry_date < o.entry_date""", (org_id, org_id)).fetchall()
    return _result("reversals_mirror", "Reversals cancel their originals", ERROR, rows,
                   "Each reversal exactly cancels its original, on or after its date.",
                   "Reversals that do not cancel their originals: {n}.")


def closed_years_zeroed(conn, org_id) -> dict:
    """After a year-end close, that year's income and expense accounts net to zero (moved to Retained Earnings)."""
    problems = []
    for p in conn.execute("SELECT starts_on, ends_on FROM fiscal_periods WHERE organization_id = %s AND is_closed "
                          "AND closing_entry_id IS NOT NULL ORDER BY starts_on", (org_id,)).fetchall():
        left = reports._profit(reports._balances(conn, org_id, p["starts_on"], p["ends_on"]))
        if left:
            problems.append({"year_start": p["starts_on"], "profit_left_open": left})
    posted_after = conn.execute(
        """SELECT e.number, e.entry_date FROM journal_entries e JOIN fiscal_periods p ON p.organization_id = e.organization_id
              AND e.entry_date BETWEEN p.starts_on AND p.ends_on
            WHERE e.organization_id = %s AND p.is_closed AND e.posted_at > p.closed_at
              AND e.transaction_type <> 'closing'""", (org_id,)).fetchall()
    problems += [{"entry": r["number"], "problem": "posted into a closed year"} for r in posted_after]
    return _result("closed_years_zeroed", "Closed years are fully closed", ERROR, problems,
                   "Every closed year moved all its profit to Retained Earnings and took no new entries.",
                   "Closed years with problems: {n}.")


def stock_counted(conn, org_id, today: date) -> dict:
    """Under the periodic method, profit is only right after counting closing stock."""
    fy = reports.fiscal_year_start(conn, org_id, today)
    pl = reports.profit_and_loss(conn, org_id, fy, today)
    problems = [{"last_stock_count": pl["last_stock_count"], "problem": "purchases since the last stock count"}] \
        if pl["stock_count_needed"] else []
    return _result("stock_counted", "Stock counted after purchases", WARNING, problems,
                   "Closing stock is counted, so cost of goods sold is right.",
                   "Stock has not been counted since the last purchases. Profit treats all purchases as sold.")


def entries_in_period(conn, org_id) -> dict:
    rows = conn.execute(
        """SELECT e.number, e.entry_date FROM journal_entries e
            WHERE e.organization_id = %s AND NOT EXISTS (
                  SELECT 1 FROM fiscal_periods p WHERE p.organization_id = e.organization_id
                     AND e.entry_date BETWEEN p.starts_on AND p.ends_on) ORDER BY e.number""", (org_id,)).fetchall()
    return _result("entries_in_period", "Entries fall in a fiscal period", ERROR, rows,
                   "Every entry is dated inside a fiscal period.", "Entries outside every fiscal period: {n}.")


def money_not_negative(conn, org_id) -> dict:
    """Cash, bank and wallets should never drop below zero on any day."""
    problems = []
    accounts = conn.execute("SELECT id, code, name, role FROM accounts WHERE organization_id = %s AND role = ANY(%s)",
                            (org_id, list(MONEY_ROLES))).fetchall()
    for a in accounts:
        led = reports.account_ledger(conn, org_id, a["id"])
        by_day: dict = {}
        for ln in led["lines"]:
            by_day[ln["entry_date"]] = ln["balance"]   # end-of-day balance (lines are date-ordered)
        low = next(((d, b) for d, b in by_day.items() if b < 0), None)
        if low:
            problems.append({"account": a["name"], "first_negative_on": low[0], "balance": low[1]})
    return _result("money_not_negative", "No negative cash, bank or wallet", WARNING, problems,
                   "Cash, bank and mobile wallets never went below zero.",
                   "Money accounts that went below zero: {n}. A sale or receipt may be missing.")


def party_advances(conn, org_id) -> dict:
    problems = []
    for p in reports.party_balances(conn, org_id):
        if p["receivable"] < 0:
            problems.append({"party": p["name"], "problem": "customer paid in advance", "amount": -p["receivable"]})
        if p["payable"] < 0:
            problems.append({"party": p["name"], "problem": "supplier paid in advance", "amount": -p["payable"]})
    return _result("party_advances", "Advances are intended", WARNING, problems,
                   "No customer or supplier has paid or been paid in advance.",
                   "Advances: {n}. Shown as liabilities/assets on the balance sheet; check none is a missing sale or purchase.")


def future_dated(conn, org_id, today: date) -> dict:
    rows = conn.execute("SELECT number, entry_date FROM journal_entries WHERE organization_id = %s AND entry_date > %s "
                        "ORDER BY number", (org_id, today)).fetchall()
    return _result("future_dated", "No future-dated entries", WARNING, rows,
                   "No entry is dated after today.", "Entries dated after today: {n}.")


def run_all(conn: psycopg.Connection, org_id, today: date | None = None) -> dict:
    today = today or clock.today()
    started = time.perf_counter()
    results = [
        entries_balanced(conn, org_id), lines_valid(conn, org_id), trial_balance_balanced(conn, org_id),
        trial_balance_recomputed(conn, org_id), accounting_equation(conn, org_id), profit_by_period(conn, org_id),
        ledgers_match(conn, org_id), _subledger(conn, org_id, "ar", "receivable", "Receivables"),
        _subledger(conn, org_id, "ap", "payable", "Payables"), drafts_linked(conn, org_id),
        reversals_mirror(conn, org_id), closed_years_zeroed(conn, org_id), entries_in_period(conn, org_id),
        money_not_negative(conn, org_id), party_advances(conn, org_id), stock_counted(conn, org_id, today),
        future_dated(conn, org_id, today),
    ]
    errors = sum(1 for r in results if not r["ok"] and r["severity"] == ERROR)
    warnings = sum(1 for r in results if not r["ok"] and r["severity"] == WARNING)
    entries = conn.execute("SELECT count(*) AS n FROM journal_entries WHERE organization_id = %s", (org_id,)).fetchone()["n"]
    ms = round((time.perf_counter() - started) * 1000)
    for r in results:
        if not r["ok"]:
            event("checks.failed", logging.ERROR if r["severity"] == ERROR else logging.WARNING, org_id=org_id,
                  check=r["code"], message=r["message"], items=r["items"][:5])
    event("checks.run", logging.ERROR if errors else logging.INFO, org_id=org_id, errors=errors,
          warnings=warnings, entries=entries, ms=ms)
    return {"ok": errors == 0, "errors": errors, "warnings": warnings, "entries": entries,
            "checked_at": today, "checks": results}


def main() -> int:
    from . import db
    from .log import setup
    setup()
    failed = False
    with db.connect() as conn:
        for org in conn.execute("SELECT id, name FROM organizations ORDER BY created_at").fetchall():
            out = run_all(conn, org["id"])
            failed |= not out["ok"]
            print(f"{org['name']}: {out['errors']} errors, {out['warnings']} warnings, {out['entries']} entries")
            for r in out["checks"]:
                if not r["ok"]:
                    print(f"  [{r['severity']}] {r['title']}: {r['message']}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
