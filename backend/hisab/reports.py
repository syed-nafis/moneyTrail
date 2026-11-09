"""Read-only financial reports. Every number comes from journal_lines; nothing is stored twice."""
from datetime import date, timedelta
from decimal import Decimal

import psycopg

DEBIT_NORMAL = ("asset", "expense")


def _signed(typ: str, debit: Decimal, credit: Decimal) -> Decimal:
    return debit - credit if typ in DEBIT_NORMAL else credit - debit


def _balances(conn, org_id, start: date | None, end: date | None) -> list[dict]:
    rows = conn.execute(
        """SELECT a.id, a.code, a.name, a.name_bn, a.type, a.role,
                  COALESCE(SUM(l.debit), 0) AS debit, COALESCE(SUM(l.credit), 0) AS credit
             FROM accounts a
             LEFT JOIN journal_lines l ON l.account_id = a.id
             LEFT JOIN journal_entries e ON e.id = l.journal_entry_id
            WHERE a.organization_id = %s AND NOT a.is_group
              AND (l.id IS NULL OR ((%s::date IS NULL OR e.entry_date >= %s) AND (%s::date IS NULL OR e.entry_date <= %s)))
            GROUP BY a.id ORDER BY a.code""",
        (org_id, start, start, end, end),
    ).fetchall()
    for r in rows:
        r["balance"] = _signed(r["type"], r["debit"], r["credit"])
    return rows


def trial_balance(conn: psycopg.Connection, org_id, as_of: date | None = None) -> dict:
    rows = [r for r in _balances(conn, org_id, None, as_of) if r["debit"] or r["credit"]]
    out = []
    for r in rows:
        net = r["debit"] - r["credit"]
        out.append({**r, "debit_balance": max(net, 0), "credit_balance": max(-net, 0)})
    total_dr = sum(r["debit_balance"] for r in out)
    total_cr = sum(r["credit_balance"] for r in out)
    return {"as_of": as_of, "rows": out, "total_debit": total_dr, "total_credit": total_cr,
            "balanced": total_dr == total_cr}


def profit_and_loss(conn, org_id, start: date, end: date) -> dict:
    rows = _balances(conn, org_id, start, end)
    income = [r for r in rows if r["type"] == "income" and r["balance"]]
    expense = [r for r in rows if r["type"] == "expense" and r["balance"]]
    ti, te = sum(r["balance"] for r in income), sum(r["balance"] for r in expense)
    return {"start": start, "end": end, "income": income, "expenses": expense,
            "total_income": ti, "total_expenses": te, "net_profit": ti - te}


def balance_sheet(conn, org_id, as_of: date) -> dict:
    rows = _balances(conn, org_id, None, as_of)
    pick = lambda t: [r for r in rows if r["type"] == t and r["balance"]]
    assets, liabilities, equity = pick("asset"), pick("liability"), pick("equity")
    profit = sum(r["balance"] for r in rows if r["type"] == "income") - sum(r["balance"] for r in rows if r["type"] == "expense")
    ta = sum(r["balance"] for r in assets)
    tl = sum(r["balance"] for r in liabilities)
    te = sum(r["balance"] for r in equity) + profit
    return {"as_of": as_of, "assets": assets, "liabilities": liabilities, "equity": equity,
            "current_profit": profit, "total_assets": ta, "total_liabilities": tl, "total_equity": te,
            "balanced": ta == tl + te}


def account_ledger(conn, org_id, account_id, start: date | None = None, end: date | None = None) -> dict:
    acc = conn.execute("SELECT * FROM accounts WHERE organization_id = %s AND id = %s", (org_id, account_id)).fetchone()
    if acc is None:
        return None
    opening = Decimal(0)
    if start:
        o = conn.execute(
            """SELECT COALESCE(SUM(l.debit),0) d, COALESCE(SUM(l.credit),0) c FROM journal_lines l
                 JOIN journal_entries e ON e.id = l.journal_entry_id WHERE l.account_id = %s AND e.entry_date < %s""",
            (account_id, start)).fetchone()
        opening = _signed(acc["type"], o["d"], o["c"])
    lines = conn.execute(
        """SELECT e.id AS entry_id, e.number, e.entry_date, e.memo, e.transaction_type, l.debit, l.credit, p.name AS party_name
             FROM journal_lines l JOIN journal_entries e ON e.id = l.journal_entry_id
             LEFT JOIN parties p ON p.id = l.party_id
            WHERE l.account_id = %s AND (%s::date IS NULL OR e.entry_date >= %s) AND (%s::date IS NULL OR e.entry_date <= %s)
            ORDER BY e.entry_date, e.number""",
        (account_id, start, start, end, end)).fetchall()
    bal = opening
    for ln in lines:
        bal += _signed(acc["type"], ln["debit"], ln["credit"])
        ln["balance"] = bal
    return {"account": acc, "opening": opening, "lines": lines, "closing": bal}


def journal(conn, org_id, start: date | None = None, end: date | None = None, limit: int = 200) -> list[dict]:
    entries = conn.execute(
        """SELECT e.*, d.source AS draft_source, d.source_text, (r.id IS NOT NULL) AS is_reversed
             FROM journal_entries e LEFT JOIN drafts d ON d.id = e.source_draft_id
             LEFT JOIN journal_entries r ON r.reverses_id = e.id
            WHERE e.organization_id = %s AND (%s::date IS NULL OR e.entry_date >= %s) AND (%s::date IS NULL OR e.entry_date <= %s)
            ORDER BY e.entry_date DESC, e.number DESC LIMIT %s""",
        (org_id, start, start, end, end, limit)).fetchall()
    if not entries:
        return []
    lines = conn.execute(
        """SELECT l.*, a.code AS account_code, a.name AS account_name, a.name_bn AS account_name_bn, p.name AS party_name
             FROM journal_lines l JOIN accounts a ON a.id = l.account_id LEFT JOIN parties p ON p.id = l.party_id
            WHERE l.journal_entry_id = ANY(%s) ORDER BY l.debit DESC, a.code""",
        ([e["id"] for e in entries],)).fetchall()
    by = {}
    for l in lines:
        by.setdefault(l["journal_entry_id"], []).append(l)
    for e in entries:
        e["lines"] = by.get(e["id"], [])
    return entries


def party_balances(conn, org_id) -> list[dict]:
    """Receivable (+) / payable (-) per party, from AR and AP lines."""
    return conn.execute(
        """SELECT p.id, p.name, p.kind, p.phone,
                  COALESCE(SUM(CASE WHEN a.role = 'ar' THEN l.debit - l.credit END), 0) AS receivable,
                  COALESCE(SUM(CASE WHEN a.role = 'ap' THEN l.credit - l.debit END), 0) AS payable
             FROM parties p
             LEFT JOIN journal_lines l ON l.party_id = p.id
             LEFT JOIN accounts a ON a.id = l.account_id
            WHERE p.organization_id = %s GROUP BY p.id ORDER BY p.name""",
        (org_id,)).fetchall()


def dashboard(conn, org_id, today: date) -> dict:
    month_start = today.replace(day=1)
    all_time = {r["role"]: r["balance"] for r in _balances(conn, org_id, None, today) if r["role"]}
    month = profit_and_loss(conn, org_id, month_start, today)
    day = profit_and_loss(conn, org_id, today, today)
    week = []
    for i in range(6, -1, -1):
        d = today - timedelta(days=i)
        s = conn.execute(
            """SELECT COALESCE(SUM(l.credit - l.debit), 0) AS v FROM journal_lines l
                 JOIN journal_entries e ON e.id = l.journal_entry_id JOIN accounts a ON a.id = l.account_id
                WHERE e.organization_id = %s AND a.role = 'sales' AND e.entry_date = %s""", (org_id, d)).fetchone()
        week.append({"date": d, "sales": s["v"]})
    pending = conn.execute(
        """SELECT count(*) FILTER (WHERE status = 'ready_for_review') AS review,
                  count(*) FILTER (WHERE status = 'needs_clarification') AS clarify
             FROM drafts WHERE organization_id = %s""", (org_id,)).fetchone()
    mfs = sum(all_time.get(k, 0) for k in ("bkash", "nagad", "rocket"))
    sales_role = lambda p: sum(r["balance"] for r in p["income"] if r["role"] == "sales")
    return {
        "today": today,
        "cash": all_time.get("cash", 0), "bank": all_time.get("bank", 0), "mfs": mfs,
        "mfs_detail": {k: all_time.get(k, 0) for k in ("bkash", "nagad", "rocket")},
        "receivables": all_time.get("ar", 0), "payables": all_time.get("ap", 0),
        "sales_today": sales_role(day), "sales_month": sales_role(month),
        "expenses_month": month["total_expenses"], "profit_month": month["net_profit"],
        "sales_week": week, "pending_review": pending["review"], "pending_clarify": pending["clarify"],
    }
