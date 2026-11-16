# Hisab AI (khoroch)

Voice-first bookkeeping for Bangladeshi SMEs and their accountants. The owner says what happened, in Bangla, Banglish or English. The accountant reviews a double-entry voucher that is ready to post.

- Design: `docs/superpowers/specs/2026-11-10-hisab-ai-design.md`
- Execution plan: `docs/superpowers/plans/2026-11-10-hisab-ai-execution-plan.md`

## Run locally

```bash
scripts/db.sh start                               # local Postgres on :5433 (no sudo)
python3 -m venv .venv && .venv/bin/pip install fastapi 'uvicorn[standard]' 'psycopg[binary]' pydantic pytest httpx anthropic
cd backend && ../.venv/bin/uvicorn hisab.api:app --reload --port 8000
cd web && npm install && npm run dev               # http://localhost:3000
```

On first load, the web app creates a demo organization ("Green Grocery") with one week of sample transactions.

Voice uses the browser's speech recognition (`bn-BD`, Chrome or Edge). Without an Anthropic API key, the deterministic rule parser handles input. Set `ANTHROPIC_API_KEY` to use Claude for sentences the rules are unsure about (model set by `HISAB_LLM_MODEL`). Set `HISAB_LLM=off` to disable it.

## Tests

```bash
cd backend && ../.venv/bin/python -m pytest -q
```

`tests/test_accounting.py` holds the accounting scenarios: a month of trading worked out by hand, templates for every transaction type, capital and drawings, transfers, VAT and split entries, reversals across months, the July–June fiscal year boundary, paisa precision, crore-scale amounts, party dues, isolation between organizations, and randomized books checked against an independent model.

## Accounting checks

15 integrity checks recompute the books by a second route and look for states that must never happen. Examples: unbalanced entries, a trial balance that differs from the raw journal lines, a broken accounting equation, AR/AP control accounts that disagree with party dues, posted drafts without entries, reversals that don't cancel, entries outside a fiscal period. Warnings flag cash or wallets that went negative, overpaid parties and future-dated entries.

- In the app: Books → Checks
- API: `GET /api/orgs/{org}/checks`
- Every organization, for cron or CI: `cd backend && ../.venv/bin/python -m hisab.checks` (exits 1 on any error)

## Logs

Every event is one JSON line on stderr and in `logs/hisab.log` (rotates at 10 MB, keeps 5 files). This covers HTTP requests with timing and request ID, parsing, LLM calls with tokens and latency, every draft step, postings, reversals, rejections, check results, and web app events (page views, mic, clicks, client errors) sent to `POST /api/events`. The web app sends an `x-request-id` with each API call, so client and server lines join on `request_id`.

```bash
tail -f logs/hisab.log | jq -c 'select(.level != "debug")'
grep '"event": "ledger.posted"' logs/hisab.log | jq '{number, total, transaction_type}'
```

Settings: `HISAB_LOG_LEVEL` (default `INFO`; `DEBUG` adds health checks and client event batches), `HISAB_LOG_FILE` (empty string turns off the file). Transaction sentences are logged, truncated to 200 characters; keys like `api_key`, `token` and `password` are redacted. The `audit_log` table stays the business record of who changed what.

## Layout

- `backend/hisab/ledger.py`: the double-entry engine, the only code that writes journal tables
- `backend/hisab/migrations/001_init.sql`: schema plus database guards (balance trigger, immutable posted entries)
- `backend/hisab/numbers.py`: Bangla and Banglish amount parser (হাজার, লাখ, দেড়, সাড়ে…)
- `backend/hisab/rules.py`, `llm.py`: text to `ParsedDraft`
- `backend/hisab/vouchers.py`: clarifying questions and deterministic templates from a draft to journal lines
- `backend/hisab/capture.py`: capture, clarify, edit, approve and reject workflow
- `backend/hisab/reports.py`: journal, ledger, trial balance, P&L, balance sheet, dues, dashboard
- `backend/hisab/checks.py`: accounting integrity checks
- `backend/hisab/log.py`: structured JSON event log
- `web/`: Next.js app (Home, Capture, Review, Books, Dues)
