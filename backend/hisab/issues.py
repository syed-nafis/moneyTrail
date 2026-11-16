"""Issue log: problems a developer needs to diagnose.

Two kinds:
- user_report: someone using the app says something is wrong (typed or spoken), optionally about
  one draft or journal entry.
- system_error: the app itself failed (speech-to-text, extraction, posting, an unhandled exception).

Each issue stores a snapshot of everything known at that moment (the draft, its source and first
proposal, the AI calls made for it, the journal entry, the audit trail), so the cause can be
found later even if the draft has since been edited.

Read them:  python -m hisab.issues [--all] [--json]      or  GET /api/issues
"""
import json
import logging
import sys

from psycopg.types.json import Jsonb

from . import log
from .log import event


def _plain(value):
    """Make a database row JSON-safe (UUID, Decimal, date -> str)."""
    return json.loads(json.dumps(value, default=str, ensure_ascii=False))


def snapshot(conn, org_id, draft_id=None, entry_id=None, source_id=None) -> dict:
    """Everything needed to work out what happened to one draft, entry or source."""
    out: dict = {}
    entry = draft = None
    if entry_id:
        entry = conn.execute("SELECT * FROM journal_entries WHERE organization_id = %s AND id = %s",
                             (org_id, entry_id)).fetchone()
        if entry:
            entry["lines"] = conn.execute(
                """SELECT a.code, a.name, l.debit, l.credit, p.name AS party FROM journal_lines l
                     JOIN accounts a ON a.id = l.account_id LEFT JOIN parties p ON p.id = l.party_id
                    WHERE l.journal_entry_id = %s ORDER BY l.debit DESC, a.code""", (entry_id,)).fetchall()
            out["entry"] = entry
            draft_id = draft_id or entry["source_draft_id"]
    if draft_id:
        draft = conn.execute("SELECT * FROM drafts WHERE organization_id = %s AND id = %s", (org_id, draft_id)).fetchone()
        if draft:
            out["draft"] = draft
            out["audit"] = conn.execute(
                "SELECT action, actor_id, detail, at FROM audit_log WHERE organization_id = %s AND entity_id = %s ORDER BY id",
                (org_id, draft_id)).fetchall()
            source_id = source_id or draft["source_id"]
    if source_id:
        src = conn.execute("SELECT * FROM sources WHERE organization_id = %s AND id = %s", (org_id, source_id)).fetchone()
        if src:
            out["source"] = src
            out["ai_calls"] = conn.execute(
                """SELECT task, provider, model, input_tokens, output_tokens, audio_seconds, cost_usd, ms, ok, error,
                          request_id, at FROM llm_calls WHERE source_id = %s ORDER BY id""", (source_id,)).fetchall()
            out["sibling_drafts"] = conn.execute(
                "SELECT id, segment_index, status, parsed->>'summary' AS summary FROM drafts WHERE source_id = %s "
                "ORDER BY segment_index", (source_id,)).fetchall()
    return _plain(out)


def record(conn, org_id, kind: str, stage: str, message: str, *, draft_id=None, entry_id=None, source_id=None,
           report_source_id=None, context: dict | None = None, user_id=None) -> dict:
    """Log one issue with a snapshot of its subject. `context` adds caller-specific facts."""
    ctx = snapshot(conn, org_id, draft_id, entry_id, source_id) if org_id else {}
    ctx.update(_plain(context or {}))
    if "draft" in ctx and not source_id:
        source_id = ctx["draft"].get("source_id")
    row = conn.execute(
        """INSERT INTO issues (organization_id, kind, stage, message, report_source_id, source_id, draft_id, entry_id,
                               context, request_id, created_by)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
        (org_id, kind, stage, message[:4000], report_source_id, source_id, draft_id, entry_id, Jsonb(ctx),
         log.request_id.get(), user_id)).fetchone()
    event("issue.logged", logging.WARNING if kind == "user_report" else logging.ERROR, issue_id=row["id"],
          org_id=org_id, kind=kind, stage=stage, message=message[:300], draft_id=draft_id, entry_id=entry_id,
          source_id=source_id)
    return row


def record_safely(org_id, stage: str, message: str, **kw) -> None:
    """Log a system error on its own connection. Used from error handlers: must never raise,
    and must survive the rollback of the request that failed."""
    from . import db
    try:
        with db.connect() as c:
            if org_id and not c.execute("SELECT 1 FROM organizations WHERE id::text = %s", (str(org_id),)).fetchone():
                org_id = None
            record(c, org_id, "system_error", stage, message, **kw)
    except Exception:
        event("issue.log_failed", logging.ERROR, stage=stage, message=message[:300], exc_info=True)


def listing(conn, org_id=None, status: str | None = "open", limit: int = 200) -> list[dict]:
    return conn.execute(
        """SELECT i.*, o.name AS organization_name FROM issues i LEFT JOIN organizations o ON o.id = i.organization_id
            WHERE (%s::uuid IS NULL OR i.organization_id = %s) AND (%s::text IS NULL OR i.status = %s)
            ORDER BY i.created_at DESC LIMIT %s""", (org_id, org_id, status, status, limit)).fetchall()


def resolve(conn, issue_id, resolution: str = "") -> dict | None:
    return conn.execute("UPDATE issues SET status = 'resolved', resolution = %s, resolved_at = now() WHERE id = %s RETURNING *",
                        (resolution, issue_id)).fetchone()


def main(argv: list[str]) -> int:
    from . import db
    with db.connect() as conn:
        rows = listing(conn, status=None if "--all" in argv else "open")
    if "--json" in argv:
        print(json.dumps(_plain(rows), ensure_ascii=False, indent=2))
        return 0
    for r in reversed(rows):
        print(f"[{r['created_at']:%Y-%m-%d %H:%M}] {r['kind']}/{r['stage']} {r['status']}  {r['organization_name'] or '-'}")
        print(f"  {r['message']}")
        ctx = r["context"]
        if d := ctx.get("draft"):
            print(f"  draft {d['id']}: \"{d['source_text'][:100]}\" -> {d['parsed'].get('summary')} [{d['parser']}]")
        if e := ctx.get("entry"):
            print(f"  entry #{e['number']} {e['entry_date']} {e['transaction_type']}")
        for c in ctx.get("ai_calls", []):
            print(f"  ai {c['task']} {c['provider']}:{c['model']} ok={c['ok']} {c['ms']}ms {c['error'] or ''}")
        print(f"  id {r['id']}  request {r['request_id'] or '-'}")
    print(f"{len(rows)} issue(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
