"""Read-only financial reports. Every number comes from journal_lines; nothing is stored twice."""
from datetime import date, timedelta
from decimal import Decimal

import psycopg

from .coa import COGS_ROLES, REVENUE_ROLES

DEBIT_NORMAL = ("asset", "expense")
# Year-end closing entries move profit to Retained Earnings; P&L must not see them.
CLOSING_TYPES = ("closing", "closing_reversal")


def _signed(typ: str, debit: Decimal, credit: Decimal) -> Decimal:
    return debit - credit if typ in DEBIT_NORMAL else credit - debit


def _balances(conn, org_id, start: date | None, end: date | None, exclude_types=()) -> list[dict]:
    """Every leaf account with its debit/credit totals over the date range (all accounts, even unused)."""
    rows = conn.execute(
        """SELECT a.id, a.code, a.name, a.name_bn, a.type, a.role,
                  COALESCE(SUM(x.debit), 0) AS debit, COALESCE(SUM(x.credit), 0) AS credit
             FROM accounts a
             LEFT JOIN (SELECT l.account_id, l.debit, l.credit FROM journal_lines l
                          JOIN journal_entries e ON e.id = l.journal_entry_id
                         WHERE e.organization_id = %s
                           AND (%s::date IS NULL OR e.entry_date >= %s) AND (%s::date IS NULL OR e.entry_date <= %s)
                           AND NOT (e.transaction_type = ANY(%s))) x ON x.account_id = a.id
            WHERE a.organization_id = %s AND NOT a.is_group
            GROUP BY a.id ORDER BY a.code""",
        (org_id, start, start, end, end, list(exclude_types), org_id),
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
    """Trading P&L: revenue - cost of goods sold = gross profit; + other income - expenses = net profit.

    Cost of goods sold uses the periodic method: purchases less returns, adjusted by stock counts
    (see adjust.stock_count). Until stock is counted, every purchase counts as sold."""
    rows = _balances(conn, org_id, start, end, CLOSING_TYPES)
    nz = lambda pred: [r for r in rows if pred(r) and r["balance"]]
    total = lambda rs: sum((r["balance"] for r in rs), Decimal(0))
    revenue = nz(lambda r: r["role"] in REVENUE_ROLES)
    other_income = nz(lambda r: r["type"] == "income" and r["role"] not in REVENUE_ROLES)
    cogs = nz(lambda r: r["role"] in COGS_ROLES)
    expenses = nz(lambda r: r["type"] == "expense" and r["role"] not in COGS_ROLES)
    tr, toi, tc, te = total(revenue), total(other_income), total(cogs), total(expenses)
    last_count = conn.execute(
        "SELECT max(counted_on) AS d FROM stock_counts WHERE organization_id = %s AND counted_on <= %s",
        (org_id, end)).fetchone()["d"]
    purchases_after = conn.execute(
        """SELECT EXISTS (SELECT 1 FROM journal_lines l JOIN journal_entries e ON e.id = l.journal_entry_id
                            JOIN accounts a ON a.id = l.account_id
                           WHERE e.organization_id = %s AND a.role = 'purchases' AND e.entry_date BETWEEN %s AND %s
                             AND (%s::date IS NULL OR e.entry_date > %s)) AS x""",
        (org_id, start, end, last_count, last_count)).fetchone()["x"]
    return {"start": start, "end": end,
            "revenue": revenue, "total_revenue": tr,
            "cost_of_sales": cogs, "total_cost_of_sales": tc, "gross_profit": tr - tc,
            "other_income": other_income, "total_other_income": toi,
            "operating_expenses": expenses, "total_operating_expenses": te,
            "income": revenue + other_income, "expenses": cogs + expenses,
            "total_income": tr + toi, "total_expenses": tc + te, "net_profit": tr - tc + toi - te,
            "last_stock_count": last_count, "stock_count_needed": purchases_after}


def _profit(rows) -> Decimal:
    return sum((r["balance"] for r in rows if r["type"] == "income"), Decimal(0)) - \
        sum((r["balance"] for r in rows if r["type"] == "expense"), Decimal(0))


def fiscal_year_start(conn, org_id, on: date) -> date:
    p = conn.execute("SELECT starts_on FROM fiscal_periods WHERE organization_id = %s AND %s BETWEEN starts_on AND ends_on",
                     (org_id, on)).fetchone()
    if p:
        return p["starts_on"]
    m = conn.execute("SELECT fiscal_year_start_month AS m FROM organizations WHERE id = %s", (org_id,)).fetchone()["m"]
    return date(on.year if on.month >= m else on.year - 1, m, 1)


def balance_sheet(conn, org_id, as_of: date) -> dict:
    rows = _balances(conn, org_id, None, as_of)
    fy = fiscal_year_start(conn, org_id, as_of)
    # Profit not yet moved to Retained Earnings by a year-end close. Closing entries are included,
    # so a closed year contributes zero here and its profit shows in Retained Earnings instead.
    current = _profit(_balances(conn, org_id, fy, as_of))
    prior = _profit(rows) - current
    pick = lambda t: [dict(r) for r in rows if r["type"] == t]
    assets, liabilities = pick("asset"), pick("liability")
    equity = [r for r in pick("equity") if r["balance"]]

    # A customer who paid in advance is owed goods: a liability, not negative receivables. Same for suppliers.
    parties = party_balances(conn, org_id, as_of)
    adv_customers = sum((-p["receivable"] for p in parties if p["receivable"] < 0), Decimal(0))
    adv_suppliers = sum((-p["payable"] for p in parties if p["payable"] < 0), Decimal(0))
    for group, role, extra in ((assets, "ar", adv_customers), (liabilities, "ap", adv_suppliers)):
        for r in group:
            if r["role"] == role:
                r["balance"] += extra
    if adv_customers:
        liabilities.append({"id": "customer_advances", "code": "2900", "name": "Advances from Customers",
                            "name_bn": "গ্রাহকের অগ্রিম", "type": "liability", "role": "customer_advances",
                            "balance": adv_customers})
    if adv_suppliers:
        assets.append({"id": "supplier_advances", "code": "1450", "name": "Advances to Suppliers",
                       "name_bn": "সরবরাহকারীকে অগ্রিম", "type": "asset", "role": "supplier_advances",
                       "balance": adv_suppliers})
    assets = [r for r in assets if r["balance"]]
    liabilities = [r for r in liabilities if r["balance"]]
    ta = sum((r["balance"] for r in assets), Decimal(0))
    tl = sum((r["balance"] for r in liabilities), Decimal(0))
    te = sum((r["balance"] for r in equity), Decimal(0)) + current + prior
    return {"as_of": as_of, "fiscal_year_start": fy, "assets": assets, "liabilities": liabilities, "equity": equity,
            "current_profit": current, "prior_unclosed_profit": prior,
            "total_assets": ta, "total_liabilities": tl, "total_equity": te, "balanced": ta == tl + te}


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
        """SELECT e.*, d.source AS draft_source, d.source_text, (r.id IS NOT NULL) AS is_reversed,
                  d.source_id, s.kind AS source_kind, (s.file_path IS NOT NULL) AS has_file, u.name AS posted_by_name
             FROM journal_entries e LEFT JOIN drafts d ON d.id = e.source_draft_id
             LEFT JOIN sources s ON s.id = d.source_id
             LEFT JOIN users u ON u.id = e.posted_by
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


def party_balances(conn, org_id, as_of: date | None = None) -> list[dict]:
    """What each customer owes us (receivable) and what we owe each supplier (payable).
    A negative figure is an advance: the party has paid, or been paid, ahead."""
    return conn.execute(
        """SELECT p.id, p.name, p.kind, p.phone,
                  COALESCE(SUM(CASE WHEN a.role = 'ar' THEN x.debit - x.credit END), 0) AS receivable,
                  COALESCE(SUM(CASE WHEN a.role = 'ap' THEN x.credit - x.debit END), 0) AS payable
             FROM parties p
             LEFT JOIN (SELECT l.party_id, l.account_id, l.debit, l.credit FROM journal_lines l
                          JOIN journal_entries e ON e.id = l.journal_entry_id
                         WHERE %s::date IS NULL OR e.entry_date <= %s) x ON x.party_id = p.id
             LEFT JOIN accounts a ON a.id = x.account_id
            WHERE p.organization_id = %s GROUP BY p.id ORDER BY p.name""",
        (as_of, as_of, org_id)).fetchall()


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
    parties = party_balances(conn, org_id, today)
    unassigned_ar = all_time.get("ar", 0) - sum(p["receivable"] for p in parties)
    unassigned_ap = all_time.get("ap", 0) - sum(p["payable"] for p in parties)
    return {
        "today": today,
        "cash": all_time.get("cash", 0), "bank": all_time.get("bank", 0), "mfs": mfs,
        "mfs_detail": {k: all_time.get(k, 0) for k in ("bkash", "nagad", "rocket")},
        "receivables": sum(p["receivable"] for p in parties if p["receivable"] > 0) + unassigned_ar,
        "payables": sum(p["payable"] for p in parties if p["payable"] > 0) + unassigned_ap,
        "customer_advances": sum(-p["receivable"] for p in parties if p["receivable"] < 0),
        "supplier_advances": sum(-p["payable"] for p in parties if p["payable"] < 0),
        "gross_profit_month": month["gross_profit"], "stock_count_needed": month["stock_count_needed"],
        "last_stock_count": month["last_stock_count"],
        "sales_today": sales_role(day), "sales_month": sales_role(month),
        "expenses_month": month["total_expenses"], "profit_month": month["net_profit"],
        "sales_week": week, "pending_review": pending["review"], "pending_clarify": pending["clarify"],
    }
