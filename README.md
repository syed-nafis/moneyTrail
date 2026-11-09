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

## Layout

- `backend/hisab/ledger.py`: the double-entry engine, the only code that writes journal tables
- `backend/hisab/migrations/001_init.sql`: schema plus database guards (balance trigger, immutable posted entries)
- `backend/hisab/numbers.py`: Bangla and Banglish amount parser (হাজার, লাখ, দেড়, সাড়ে…)
- `backend/hisab/rules.py`, `llm.py`: text to `ParsedDraft`
- `backend/hisab/vouchers.py`: clarifying questions and deterministic templates from a draft to journal lines
- `backend/hisab/capture.py`: capture, clarify, edit, approve and reject workflow
- `backend/hisab/reports.py`: journal, ledger, trial balance, P&L, balance sheet, dues, dashboard
- `web/`: Next.js app (Home, Capture, Review, Books, Dues)
