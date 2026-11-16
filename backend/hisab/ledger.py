"""Deterministic double-entry engine. The only writer of journal tables."""
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from uuid import UUID

import logging

import psycopg

from . import clock
from .log import event

CENT = Decimal("0.01")
# Entries may be dated ahead (post-dated cheques), but not absurdly: a mistyped year must not open decades of periods.
MAX_DAYS_AHEAD = 366


class LedgerError(ValueError):
    pass


class NeedsAction(LedgerError):
    """The request is fine but a person must do something first (answer a question, confirm a flag).
    Not a fault, so it is not logged as an issue."""


@dataclass
class Line:
    debit: Decimal = Decimal(0)
    credit: Decimal = Decimal(0)
    account_id: UUID | str | None = None
    role: str | None = None          # resolve account by template role instead of id
    party_id: UUID | str | None = None
    memo: str | None = None

    def __post_init__(self):
        self.debit = money(self.debit)
        self.credit = money(self.credit)


@dataclass
class Entry:
    entry_date: date
    transaction_type: str
    lines: list[Line]
    memo: str | None = None
    source_draft_id: UUID | str | None = None
    reverses_id: UUID | str | None = None
    meta: dict = field(default_factory=dict)


def money(v) -> Decimal:
    d = Decimal(str(v or 0))
    if d != d.quantize(CENT, rounding=ROUND_HALF_UP):
        raise LedgerError(f"amount {v} has more than 2 decimal places")
    return d.quantize(CENT)


def resolve_accounts(conn: psycopg.Connection, org_id, lines: list[Line]) -> list[dict]:
    rows = conn.execute(
        "SELECT id, role, is_group, is_active FROM accounts WHERE organization_id = %s", (org_id,)
    ).fetchall()
    by_id = {str(r["id"]): r for r in rows}
    by_role = {r["role"]: r for r in rows if r["role"]}
    out = []
    for ln in lines:
        acc = by_id.get(str(ln.account_id)) if ln.account_id else by_role.get(ln.role)
        if acc is None:
            raise LedgerError(f"unknown account {ln.account_id or ln.role!r} for this organization")
        if acc["is_group"]:
            raise LedgerError(f"account {acc['role'] or acc['id']} is a group; post to a leaf account")
        if not acc["is_active"]:
            raise LedgerError(f"account {acc['role'] or acc['id']} is inactive")
        out.append(acc)
    return out


def validate(entry: Entry) -> None:
    if len(entry.lines) < 2:
        raise LedgerError("an entry needs at least two lines")
    for ln in entry.lines:
        if ln.debit < 0 or ln.credit < 0:
            raise LedgerError("amounts must be positive")
        if (ln.debit > 0) == (ln.credit > 0):
            raise LedgerError("each line must have either a debit or a credit")
    dr = sum(ln.debit for ln in entry.lines)
    cr = sum(ln.credit for ln in entry.lines)
    if dr != cr:
        raise LedgerError(f"entry does not balance: debit {dr} vs credit {cr}")


def ensure_period(conn, org_id, d: date) -> dict | None:
    """The fiscal period covering `d`. Years after the last one are opened automatically;
    dates before the first year of the books are refused (use opening balances instead)."""
    sql = "SELECT * FROM fiscal_periods WHERE organization_id = %s AND %s BETWEEN starts_on AND ends_on"
    p = conn.execute(sql, (org_id, d)).fetchone()
    if p is not None:
        return p
    last = conn.execute("SELECT max(ends_on) AS e FROM fiscal_periods WHERE organization_id = %s", (org_id,)).fetchone()["e"]
    if last is None or d < last:
        return None
    if d > max(clock.today(), last) + timedelta(days=MAX_DAYS_AHEAD):
        raise LedgerError(f"{d} is too far in the future")
    while last < d:
        start = last + timedelta(days=1)
        last = date(start.year + 1, start.month, 1) - timedelta(days=1)
        conn.execute("INSERT INTO fiscal_periods (organization_id, starts_on, ends_on) VALUES (%s, %s, %s)",
                     (org_id, start, last))
        event("period.opened", org_id=org_id, starts_on=start, ends_on=last, reason="first entry in a new fiscal year")
    return conn.execute(sql, (org_id, d)).fetchone()


def _check_period(conn, org_id, d: date) -> None:
    p = ensure_period(conn, org_id, d)
    if p is None:
        raise LedgerError(f"no fiscal period covers {d}")
    if p["is_closed"]:
        raise LedgerError(f"fiscal period for {d} is closed")


def _check_parties(conn, org_id, lines: list[Line]) -> None:
    ids = {str(ln.party_id) for ln in lines if ln.party_id}
    if not ids:
        return
    found = conn.execute(
        "SELECT count(*) AS n FROM parties WHERE organization_id = %s AND id::text = ANY(%s)", (org_id, list(ids))
    ).fetchone()["n"]
    if found != len(ids):
        raise LedgerError("party does not belong to this organization")


def post(conn: psycopg.Connection, org_id, entry: Entry, posted_by=None) -> dict:
    """Validate and post an entry atomically. Returns the journal entry row with lines."""
    try:
        je = _post(conn, org_id, entry, posted_by)
    except LedgerError as e:
        event("ledger.post_rejected", logging.WARNING, org_id=org_id, transaction_type=entry.transaction_type,
              entry_date=entry.entry_date, reason=str(e), draft_id=entry.source_draft_id)
        raise
    event("ledger.posted", org_id=org_id, entry_id=je["id"], number=je["number"], entry_date=je["entry_date"],
          transaction_type=je["transaction_type"], total=sum(l["debit"] for l in je["lines"]),
          lines=len(je["lines"]), draft_id=je["source_draft_id"], reverses_id=je["reverses_id"], posted_by=posted_by)
    return je


def _post(conn: psycopg.Connection, org_id, entry: Entry, posted_by=None) -> dict:
    validate(entry)
    with conn.transaction():
        accounts = resolve_accounts(conn, org_id, entry.lines)
        _check_period(conn, org_id, entry.entry_date)
        _check_parties(conn, org_id, entry.lines)
        je = conn.execute(
            """INSERT INTO journal_entries
                 (organization_id, entry_date, memo, transaction_type, source_draft_id, reverses_id, posted_by)
               VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING *""",
            (org_id, entry.entry_date, entry.memo, entry.transaction_type,
             entry.source_draft_id, entry.reverses_id, posted_by),
        ).fetchone()
        for ln, acc in zip(entry.lines, accounts):
            conn.execute(
                """INSERT INTO journal_lines (journal_entry_id, account_id, party_id, debit, credit, memo)
                   VALUES (%s, %s, %s, %s, %s, %s)""",
                (je["id"], acc["id"], ln.party_id, ln.debit, ln.credit, ln.memo),
            )
        conn.execute(
            "INSERT INTO audit_log (organization_id, actor_id, action, entity, entity_id, detail) VALUES (%s,%s,%s,%s,%s,%s)",
            (org_id, posted_by, "post", "journal_entry", je["id"],
             psycopg.types.json.Jsonb({"type": entry.transaction_type, "draft": str(entry.source_draft_id or "")})),
        )
    return get_entry(conn, org_id, je["id"])


def reverse(conn: psycopg.Connection, org_id, entry_id, on: date, user_id=None, memo: str | None = None,
            transaction_type: str = "reversal") -> dict:
    """Post a mirror entry that cancels `entry_id`. The original stays untouched."""
    orig = get_entry(conn, org_id, entry_id)
    if orig is None:
        raise LedgerError("entry not found")
    if orig["transaction_type"] == "closing" and transaction_type != "closing_reversal":
        raise LedgerError("a year-end closing entry is undone by reopening the year")
    if orig["reverses_id"]:
        raise LedgerError("a reversal cannot itself be reversed; post a new entry instead")
    taken = conn.execute("SELECT 1 FROM journal_entries WHERE reverses_id = %s", (entry_id,)).fetchone()
    if taken:
        raise LedgerError("entry is already reversed")
    if on < orig["entry_date"]:
        raise LedgerError(f"a reversal cannot be dated before the entry it reverses ({orig['entry_date']})")
    lines = [Line(account_id=l["account_id"], party_id=l["party_id"], debit=l["credit"], credit=l["debit"], memo=l["memo"])
             for l in orig["lines"]]
    try:
        rev = post(conn, org_id, Entry(on, transaction_type, lines, memo or f"Reversal of #{orig['number']}",
                                       reverses_id=entry_id), posted_by=user_id)
    except psycopg.errors.UniqueViolation:      # two people reversed the same entry at once
        raise LedgerError("entry is already reversed") from None
    event("ledger.reversed", org_id=org_id, entry_id=entry_id, number=orig["number"], reversal_id=rev["id"],
          reversal_number=rev["number"], on=on, user_id=user_id)
    return rev


def get_entry(conn: psycopg.Connection, org_id, entry_id) -> dict | None:
    je = conn.execute(
        "SELECT * FROM journal_entries WHERE organization_id = %s AND id = %s", (org_id, entry_id)
    ).fetchone()
    if je is None:
        return None
    je["lines"] = conn.execute(
        """SELECT l.*, a.code AS account_code, a.name AS account_name, a.name_bn AS account_name_bn,
                  p.name AS party_name
             FROM journal_lines l JOIN accounts a ON a.id = l.account_id
             LEFT JOIN parties p ON p.id = l.party_id
            WHERE l.journal_entry_id = %s ORDER BY l.debit DESC, a.code""",
        (entry_id,),
    ).fetchall()
    return je
