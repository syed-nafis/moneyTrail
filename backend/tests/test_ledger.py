from datetime import date
from decimal import Decimal

import psycopg
import pytest

from hisab import ledger
from hisab.ledger import Entry, LedgerError, Line

D = date(2026, 11, 10)


def oid(org):
    return org["organization"]["id"]


def sale(amount=25000):
    return Entry(D, "sale", [Line(role="bkash", debit=amount), Line(role="sales", credit=amount)], "Vegetable sale")


def test_post_balanced_entry(conn, org):
    je = ledger.post(conn, oid(org), sale())
    assert je["transaction_type"] == "sale"
    assert sum(l["debit"] for l in je["lines"]) == sum(l["credit"] for l in je["lines"]) == Decimal("25000.00")


@pytest.mark.parametrize("lines,msg", [
    ([Line(role="cash", debit=100)], "at least two"),
    ([Line(role="cash", debit=100), Line(role="sales", credit=90)], "does not balance"),
    ([Line(role="cash", debit=100, credit=100), Line(role="sales", credit=0)], "either a debit or a credit"),
    ([Line(role="cash", debit=-5), Line(role="sales", credit=-5)], "positive"),
])
def test_rejects_invalid(conn, org, lines, msg):
    with pytest.raises(LedgerError, match=msg):
        ledger.post(conn, oid(org), Entry(D, "x", lines))


def test_rejects_fractional_paisa():
    with pytest.raises(LedgerError, match="2 decimal"):
        Line(role="cash", debit="10.005")


def test_rejects_group_and_foreign_accounts(conn, org):
    with pytest.raises(LedgerError, match="unknown account"):
        ledger.post(conn, oid(org), Entry(D, "x", [Line(role="nope", debit=1), Line(role="sales", credit=1)]))
    groups = conn.execute("SELECT id FROM accounts WHERE organization_id=%s AND is_group LIMIT 1", (oid(org),)).fetchone()
    with pytest.raises(LedgerError, match="group"):
        ledger.post(conn, oid(org), Entry(D, "x", [Line(account_id=groups["id"], debit=1), Line(role="sales", credit=1)]))


def test_rejects_date_outside_period(conn, org):
    with pytest.raises(LedgerError, match="no fiscal period"):
        ledger.post(conn, oid(org), Entry(date(2020, 1, 1), "sale", sale().lines))


def test_rejects_closed_period(conn, org):
    conn.execute("UPDATE fiscal_periods SET is_closed = true WHERE organization_id=%s", (oid(org),))
    with pytest.raises(LedgerError, match="closed"):
        ledger.post(conn, oid(org), sale())


def test_posted_entries_are_immutable(conn, org):
    je = ledger.post(conn, oid(org), sale())
    with pytest.raises(psycopg.errors.RaiseException, match="immutable"):
        conn.execute("UPDATE journal_lines SET debit = 1 WHERE journal_entry_id = %s", (je["id"],))
    with pytest.raises(psycopg.errors.RaiseException, match="immutable"):
        conn.execute("DELETE FROM journal_entries WHERE id = %s", (je["id"],))


def test_database_rejects_unbalanced_insert_bypassing_engine(conn, org):
    acc = conn.execute("SELECT id FROM accounts WHERE organization_id=%s AND role='cash'", (oid(org),)).fetchone()
    with pytest.raises(psycopg.errors.RaiseException, match="unbalanced"):
        with conn.transaction():
            je = conn.execute("INSERT INTO journal_entries (organization_id, entry_date, transaction_type) VALUES (%s,%s,'x') RETURNING id",
                              (oid(org), D)).fetchone()
            conn.execute("INSERT INTO journal_lines (journal_entry_id, account_id, debit) VALUES (%s,%s,100)", (je["id"], acc["id"]))


def test_reverse_creates_mirror_once(conn, org):
    je = ledger.post(conn, oid(org), sale(500))
    rev = ledger.reverse(conn, oid(org), je["id"], D)
    assert rev["reverses_id"] == je["id"]
    by_acc = {l["account_code"]: (l["debit"], l["credit"]) for l in rev["lines"]}
    assert by_acc["1310"] == (0, Decimal("500.00")) and by_acc["4100"] == (Decimal("500.00"), 0)
    with pytest.raises(LedgerError, match="already reversed"):
        ledger.reverse(conn, oid(org), je["id"], D)
    with pytest.raises(LedgerError, match="cannot itself be reversed"):
        ledger.reverse(conn, oid(org), rev["id"], D)


def test_party_from_other_org_rejected(conn, org):
    from hisab.coa import create_organization
    other = create_organization(conn, "Other Shop", today=D)
    p = conn.execute("INSERT INTO parties (organization_id, name, kind) VALUES (%s,'Rahim','supplier') RETURNING id",
                     (other["organization"]["id"],)).fetchone()
    with pytest.raises(LedgerError, match="party"):
        ledger.post(conn, oid(org), Entry(D, "x", [Line(role="ap", debit=1, party_id=p["id"]), Line(role="cash", credit=1)]))
