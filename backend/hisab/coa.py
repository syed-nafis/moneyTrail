"""Standard Bangladesh SME chart of accounts and organization setup."""
from datetime import date

import psycopg

from . import clock
from .log import event

# (code, name, name_bn, type, role, parent_code, is_group)
TEMPLATE = [
    ("1000", "Assets", "সম্পদ", "asset", None, None, True),
    ("1100", "Cash in Hand", "নগদ টাকা", "asset", "cash", "1000", False),
    ("1200", "Bank", "ব্যাংক", "asset", "bank", "1000", False),
    ("1300", "Mobile Financial Services", "মোবাইল ব্যাংকিং", "asset", None, "1000", True),
    ("1310", "bKash", "বিকাশ", "asset", "bkash", "1300", False),
    ("1320", "Nagad", "নগদ (MFS)", "asset", "nagad", "1300", False),
    ("1330", "Rocket", "রকেট", "asset", "rocket", "1300", False),
    ("1400", "Accounts Receivable", "পাওনা (বাকি)", "asset", "ar", "1000", False),
    ("1500", "Inventory", "মজুদ পণ্য", "asset", "inventory", "1000", False),
    ("1600", "Furniture & Equipment", "আসবাব ও যন্ত্রপাতি", "asset", "fixed_assets", "1000", False),
    ("1690", "Accumulated Depreciation", "পুঞ্জীভূত অবচয়", "asset", "accum_depreciation", "1000", False),
    ("2000", "Liabilities", "দায়", "liability", None, None, True),
    ("2100", "Accounts Payable", "দেনা", "liability", "ap", "2000", False),
    ("2200", "Loan Payable", "ঋণ", "liability", "loan", "2000", False),
    ("2300", "VAT Payable", "ভ্যাট প্রদেয়", "liability", "vat_payable", "2000", False),
    ("3000", "Equity", "মালিকানা", "equity", None, None, True),
    ("3100", "Owner's Capital", "মূলধন", "equity", "capital", "3000", False),
    ("3200", "Owner's Drawings", "উত্তোলন", "equity", "drawings", "3000", False),
    ("3300", "Retained Earnings", "সংরক্ষিত মুনাফা", "equity", "retained", "3000", False),
    ("4000", "Income", "আয়", "income", None, None, True),
    ("4100", "Sales", "বিক্রি", "income", "sales", "4000", False),
    ("4150", "Sales Returns", "বিক্রয় ফেরত", "income", "sales_returns", "4000", False),
    ("4200", "Service Revenue", "সেবা আয়", "income", "service_revenue", "4000", False),
    ("4900", "Other Income", "অন্যান্য আয়", "income", "other_income", "4000", False),
    ("4950", "Discount Received", "প্রাপ্ত ছাড়", "income", "discount_received", "4000", False),
    ("5000", "Purchases", "ক্রয়", "expense", "purchases", None, False),
    ("5100", "Purchase Returns", "ক্রয় ফেরত", "expense", "purchase_returns", None, False),
    ("5200", "Stock Adjustment", "মজুদ সমন্বয়", "expense", "stock_adjustment", None, False),
    ("6000", "Operating Expenses", "পরিচালন খরচ", "expense", None, None, True),
    ("6100", "Salary & Wages", "বেতন", "expense", "expense:salary", "6000", False),
    ("6200", "Rent", "ভাড়া", "expense", "expense:rent", "6000", False),
    ("6300", "Utilities", "বিদ্যুৎ/গ্যাস/পানি বিল", "expense", "expense:utilities", "6000", False),
    ("6400", "Transport", "পরিবহন", "expense", "expense:transport", "6000", False),
    ("6500", "Marketing", "বিজ্ঞাপন", "expense", "expense:marketing", "6000", False),
    ("6600", "Mobile & Internet", "মোবাইল ও ইন্টারনেট", "expense", "expense:telecom", "6000", False),
    ("6700", "Repairs & Maintenance", "মেরামত", "expense", "expense:repairs", "6000", False),
    ("6800", "Bank & MFS Charges", "ব্যাংক/বিকাশ চার্জ", "expense", "expense:charges", "6000", False),
    ("6850", "Interest Expense", "সুদ খরচ", "expense", "expense:interest", "6000", False),
    ("6860", "Discount Allowed", "প্রদত্ত ছাড়", "expense", "discount_allowed", "6000", False),
    ("6900", "Miscellaneous", "বিবিধ খরচ", "expense", "expense:misc", "6000", False),
    ("6950", "Depreciation", "অবচয়", "expense", "depreciation", "6000", False),
]

# Cost of goods sold under the periodic method: purchases, less returns, adjusted to the counted closing stock.
COGS_ROLES = ("purchases", "purchase_returns", "stock_adjustment")
REVENUE_ROLES = ("sales", "sales_returns", "service_revenue")

EXPENSE_CATEGORIES = [r[4].split(":", 1)[1] for r in TEMPLATE if r[4] and r[4].startswith("expense:")]


def create_organization(conn: psycopg.Connection, name: str, owner_name: str = "Owner",
                        accountant_name: str | None = "Accountant", today: date | None = None) -> dict:
    """Create an org with the standard chart, an open fiscal year and starter users."""
    today = today or clock.today()
    with conn.transaction():
        org = conn.execute("INSERT INTO organizations (name) VALUES (%s) RETURNING *", (name,)).fetchone()
        ids: dict[str, str] = {}
        for code, acc_name, bn, typ, role, parent, group in TEMPLATE:
            row = conn.execute(
                """INSERT INTO accounts (organization_id, code, name, name_bn, type, role, parent_id, is_group)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                (org["id"], code, acc_name, bn, typ, role, ids.get(parent), group),
            ).fetchone()
            ids[code] = row["id"]
        # Bangladesh fiscal year: July–June.
        start_year = today.year if today.month >= org["fiscal_year_start_month"] else today.year - 1
        conn.execute(
            "INSERT INTO fiscal_periods (organization_id, starts_on, ends_on) VALUES (%s, %s, %s)",
            (org["id"], date(start_year, 7, 1), date(start_year + 1, 6, 30)),
        )
        users = {}
        for role, uname in (("owner", owner_name), ("accountant", accountant_name)):
            if not uname:
                continue
            u = conn.execute("INSERT INTO users (name) VALUES (%s) RETURNING *", (uname,)).fetchone()
            conn.execute("INSERT INTO memberships VALUES (%s, %s, %s)", (org["id"], u["id"], role))
            users[role] = u
    event("org.created", org_id=org["id"], name=name, accounts=len(TEMPLATE), fiscal_year_start=date(start_year, 7, 1),
          users=sorted(users))
    return {"organization": org, "users": users}
