"""Accountant adjustments: opening balances, stock counts, depreciation, year-end close.

Every adjustment is an ordinary journal entry posted through the ledger engine,
so the same guards (balance, open period, immutability) apply.
"""
import logging
from datetime import date, timedelta
from decimal import Decimal

import psycopg

from . import ledger, reports
from .ledger import Entry, LedgerError, Line, money
from .log import event

# Accounts that can carry an opening balance, and the side the balance normally sits on.
OPENING_ROLES = {
    "cash": "debit", "bank": "debit", "bkash": "debit", "nagad": "debit", "rocket": "debit", "ar": "debit",
    "inventory": "debit", "fixed_assets": "debit", "accum_depreciation": "credit",
    "ap": "credit", "loan": "credit", "vat_payable": "credit",
}


def _party(conn, org_id, name: str, kind: str):
    row = conn.execute("SELECT id FROM parties WHERE organization_id = %s AND lower(name) = lower(%s)",
                       (org_id, name)).fetchone()
    if row:
        return row["id"]
    pid = conn.execute("INSERT INTO parties (organization_id, name, kind) VALUES (%s, %s, %s) RETURNING id",
                       (org_id, name, kind)).fetchone()["id"]
    event("party.created", org_id=org_id, party_id=pid, name=name, kind=kind)
    return pid


def _active(conn, org_id, transaction_type: str):
    """Latest entry of this type that has not been reversed."""
    return conn.execute(
        """SELECT e.* FROM journal_entries e WHERE e.organization_id = %s AND e.transaction_type = %s
              AND NOT EXISTS (SELECT 1 FROM journal_entries r WHERE r.reverses_id = e.id)
            ORDER BY e.entry_date DESC, e.number DESC LIMIT 1""", (org_id, transaction_type)).fetchone()


def opening_balances(conn: psycopg.Connection, org_id, on: date, items: list[dict], user_id=None) -> dict:
    """Post what the business already had when it started using Hisab.

    items: [{"role": "cash", "amount": 25000}, {"role": "ar", "amount": 4000, "party": "Suman"}, ...]
    The difference between what it owns and what it owes is the owner's capital.
    """
    if _active(conn, org_id, "opening"):
        raise LedgerError("opening balances are already posted; reverse that entry to redo them")
    if conn.execute("SELECT 1 FROM journal_entries WHERE organization_id = %s AND entry_date < %s LIMIT 1",
                    (org_id, on)).fetchone():
        raise LedgerError("opening balances must be dated on or before the first transaction")
    lines = []
    for it in items:
        role, amount = it.get("role"), money(it.get("amount"))
        if role not in OPENING_ROLES:
            raise LedgerError(f"{role!r} cannot have an opening balance")
        if amount < 0:
            raise LedgerError("opening amounts must be positive")
        if amount == 0:
            continue
        party = None
        if role in ("ar", "ap"):
            if not it.get("party"):
                raise LedgerError("receivables and payables need a party name for each amount")
            party = _party(conn, org_id, it["party"], "customer" if role == "ar" else "supplier")
        side = OPENING_ROLES[role]
        lines.append(Line(role=role, party_id=party, **{side: amount}))
    if not lines:
        raise LedgerError("enter at least one opening balance")
    diff = sum(l.debit for l in lines) - sum(l.credit for l in lines)
    if diff > 0:
        lines.append(Line(role="capital", credit=diff, memo="Opening capital"))
    elif diff < 0:
        lines.append(Line(role="capital", debit=-diff, memo="Opening capital (owes more than owns)"))
    if len(lines) < 2:
        raise LedgerError("opening balances must include at least one asset or liability")
    je = ledger.post(conn, org_id, Entry(on, "opening", lines, "Opening balances"), posted_by=user_id)
    event("adjust.opening_balances", org_id=org_id, entry_id=je["id"], on=on, lines=len(lines), capital=diff)
    return je


def stock_count(conn: psycopg.Connection, org_id, on: date, value, user_id=None) -> dict | None:
    """Set Inventory to the counted value of stock on hand (periodic method).

    The difference goes to Stock Adjustment, part of cost of goods sold:
    COGS = opening stock + purchases - purchase returns - closing stock.
    Returns None when the count equals the book value.
    """
    value = money(value)
    if value < 0:
        raise LedgerError("stock value cannot be negative")
    later = conn.execute("SELECT counted_on FROM stock_counts WHERE organization_id = %s AND counted_on > %s LIMIT 1",
                         (org_id, on)).fetchone()
    if later:
        raise LedgerError(f"a later stock count exists ({later['counted_on']}); count stock in date order")
    book = next((r["balance"] for r in reports.trial_balance(conn, org_id, on)["rows"] if r["role"] == "inventory"),
                Decimal(0))
    delta = value - book
    je = None
    if delta:
        lines = ([Line(role="inventory", debit=delta), Line(role="stock_adjustment", credit=delta)] if delta > 0 else
                 [Line(role="stock_adjustment", debit=-delta), Line(role="inventory", credit=-delta)])
        je = ledger.post(conn, org_id, Entry(on, "stock_count", lines, f"Stock count: {value} (book {book})"),
                         posted_by=user_id)
    conn.execute("INSERT INTO stock_counts (organization_id, counted_on, value, book_value, journal_entry_id, counted_by) "
                 "VALUES (%s, %s, %s, %s, %s, %s)", (org_id, on, value, book, je and je["id"], user_id))
    event("adjust.stock_count", org_id=org_id, on=on, counted=value, book=book, adjustment=delta,
          entry_id=je and je["id"])
    return je


def depreciation(conn: psycopg.Connection, org_id, on: date, amount, user_id=None) -> dict:
    """Charge depreciation on furniture and equipment. Cannot exceed their remaining book value."""
    amount = money(amount)
    if amount <= 0:
        raise LedgerError("depreciation must be more than zero")
    b = {r["role"]: r["balance"] for r in reports.trial_balance(conn, org_id, on)["rows"]}
    remaining = b.get("fixed_assets", Decimal(0)) + b.get("accum_depreciation", Decimal(0))  # accum is negative
    if amount > remaining:
        raise LedgerError(f"depreciation {amount} is more than the remaining book value {remaining}")
    je = ledger.post(conn, org_id, Entry(on, "depreciation", [Line(role="depreciation", debit=amount),
                                                               Line(role="accum_depreciation", credit=amount)],
                                         "Depreciation"), posted_by=user_id)
    event("adjust.depreciation", org_id=org_id, on=on, amount=amount, entry_id=je["id"])
    return je


def periods(conn, org_id) -> list[dict]:
    rows = conn.execute("SELECT * FROM fiscal_periods WHERE organization_id = %s ORDER BY starts_on", (org_id,)).fetchall()
    for p in rows:
        pl = reports.profit_and_loss(conn, org_id, p["starts_on"], p["ends_on"])
        p["net_profit"] = pl["net_profit"]
        p["stock_count_needed"] = pl["stock_count_needed"]
        p["pending_drafts"] = _pending(conn, org_id, p)
    return rows


def _pending(conn, org_id, p) -> int:
    return conn.execute(
        """SELECT count(*) AS n FROM drafts WHERE organization_id = %s AND status IN ('needs_clarification', 'ready_for_review')
              AND (parsed->>'entry_date')::date BETWEEN %s AND %s""", (org_id, p["starts_on"], p["ends_on"])).fetchone()["n"]


def _period(conn, org_id, period_id) -> dict:
    p = conn.execute("SELECT * FROM fiscal_periods WHERE organization_id = %s AND id = %s FOR UPDATE",
                     (org_id, period_id)).fetchone()
    if p is None:
        raise LedgerError("fiscal period not found")
    return p


def close_year(conn: psycopg.Connection, org_id, period_id, user_id=None) -> dict:
    """Close a fiscal year: move its profit to Retained Earnings and its drawings to Owner's Capital,
    then lock the year against new postings. The next year opens if it does not exist."""
    from . import checks
    with conn.transaction():
        p = _period(conn, org_id, period_id)
        if p["is_closed"]:
            raise LedgerError("this fiscal year is already closed")
        if conn.execute("SELECT 1 FROM fiscal_periods WHERE organization_id = %s AND starts_on < %s AND NOT is_closed",
                        (org_id, p["starts_on"])).fetchone():
            raise LedgerError("close earlier fiscal years first")
        if n := _pending(conn, org_id, p):
            raise LedgerError(f"{n} drafts dated in this year are still waiting; post or reject them first")
        result = checks.run_all(conn, org_id)
        if not result["ok"]:
            bad = ", ".join(c["title"] for c in result["checks"] if not c["ok"] and c["severity"] == "error")
            raise LedgerError(f"the books have errors; fix them before closing: {bad}")

        rows = reports._balances(conn, org_id, p["starts_on"], p["ends_on"])
        lines, profit = [], Decimal(0)
        for r in rows:
            net = r["debit"] - r["credit"]       # debit-side balance of this account for the year
            if r["type"] in ("income", "expense") and net:
                profit -= net
                lines.append(Line(account_id=r["id"], debit=-net if net < 0 else 0, credit=net if net > 0 else 0))
        drawings = next((r["debit"] - r["credit"] for r in reports._balances(conn, org_id, None, p["ends_on"])
                         if r["role"] == "drawings"), Decimal(0))
        if drawings > 0:
            lines += [Line(role="capital", debit=drawings, memo="Drawings closed to capital"),
                      Line(role="drawings", credit=drawings)]
        if profit > 0:
            lines.append(Line(role="retained", credit=profit, memo="Profit for the year"))
        elif profit < 0:
            lines.append(Line(role="retained", debit=-profit, memo="Loss for the year"))
        je = None
        if len(lines) >= 2:
            je = ledger.post(conn, org_id, Entry(p["ends_on"], "closing", lines,
                                                 f"Year-end close {p['starts_on']:%Y}-{p['ends_on']:%y}"),
                             posted_by=user_id)
        conn.execute("UPDATE fiscal_periods SET is_closed = true, closed_at = now(), closing_entry_id = %s WHERE id = %s",
                     (je and je["id"], period_id))
        ledger.ensure_period(conn, org_id, p["ends_on"] + timedelta(days=1))
    event("period.closed", org_id=org_id, period_id=period_id, starts_on=p["starts_on"], ends_on=p["ends_on"],
          profit=profit, drawings=drawings, entry_id=je and je["id"], user_id=user_id)
    return {"period_id": period_id, "profit": profit, "drawings_closed": drawings, "closing_entry": je}


def reopen_year(conn: psycopg.Connection, org_id, period_id, user_id=None) -> dict:
    """Reopen the most recently closed year: reverse its closing entry and unlock it."""
    with conn.transaction():
        p = _period(conn, org_id, period_id)
        if not p["is_closed"]:
            raise LedgerError("this fiscal year is not closed")
        if conn.execute("SELECT 1 FROM fiscal_periods WHERE organization_id = %s AND starts_on > %s AND is_closed",
                        (org_id, p["starts_on"])).fetchone():
            raise LedgerError("reopen later fiscal years first")
        conn.execute("UPDATE fiscal_periods SET is_closed = false, closed_at = NULL, closing_entry_id = NULL WHERE id = %s",
                     (period_id,))
        if p["closing_entry_id"]:
            ledger.reverse(conn, org_id, p["closing_entry_id"], p["ends_on"], user_id,
                           memo="Year reopened", transaction_type="closing_reversal")
    event("period.reopened", logging.WARNING, org_id=org_id, period_id=period_id, starts_on=p["starts_on"], user_id=user_id)
    return {"period_id": period_id, "reopened": True}
