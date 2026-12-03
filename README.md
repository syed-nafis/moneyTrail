# Hisab AI (khoroch)

Voice-first bookkeeping for Bangladeshi SMEs and their accountants. The owner says what happened (or photographs the receipt), in Bangla, Banglish or English. The accountant reviews a double-entry voucher that is ready to post.

- Design: `docs/superpowers/specs/2026-11-10-hisab-ai-design.md`
- Execution plan: `docs/superpowers/plans/2026-11-10-hisab-ai-execution-plan.md`

## Rules the code keeps

1. The AI only proposes. Deterministic code (`vouchers.py`) picks the accounts and `ledger.py` validates and posts.
2. Nothing is posted without a person approving it. Flags marked `block` (likely duplicate, same file uploaded twice, unusual amount, similar party name, future date, unexplained extra amounts) need an explicit yes on top of that.
3. Posted entries are never edited or deleted. Corrections are reversals.
4. Every entry balances, uses this organization's accounts, and links to its source: the voice clip, the photo or the typed text.
5. Money is `Decimal` / `NUMERIC(18,2)`. Never a float.
6. AI providers sit behind two interfaces (`LLMClient`, `SpeechToText`) and are swapped by an environment variable.
7. When the input is unclear, the draft asks a question instead of guessing.

## Run locally

```bash
scripts/db.sh start                               # local Postgres on :5433 (no sudo)
python3 -m venv .venv && .venv/bin/pip install -e 'backend[anthropic,dev]'
cd backend && ../.venv/bin/uvicorn hisab.api:app --reload --port 8000
cd web && npm install && npm run dev               # http://localhost:3000
```

On first load, the web app creates a demo organization ("Green Grocery") with one week of sample transactions.

## AI providers

Without any key the app still works: the rule parser reads one transaction per typed note, and voice uses the browser's own speech recognition (Chrome or Edge). Receipt photos need an LLM.

| Variable | Meaning |
|---|---|
| `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `SONIOX_API_KEY` | Provider keys. A provider is available when its key is set. |
| `HISAB_LLM_PROVIDER` | `anthropic` or `gemini`. Default: Anthropic if its key is set, else Gemini. |
| `HISAB_STT_PROVIDER` | `soniox` or `gemini`. Default: Soniox if its key is set, else Gemini. |
| `HISAB_ANTHROPIC_MODEL` | Default `claude-opus-5-5`. `claude-haiku-5-5` costs about 40 times less per call. |
| `HISAB_GEMINI_MODEL`, `HISAB_GEMINI_STT_MODEL` | Default `gemini-2.5-flash`. |
| `HISAB_SONIOX_MODEL` | Default `stt-async-v6`. |
| `HISAB_LLM=off` | Turn the LLM off (rule parser only). |
| `HISAB_STORAGE` | Folder for voice clips and photos. Default `storage/`. |
| `HISAB_DEV_CLAUDE_CODE=1` | Testing only: allow the `claude-code` provider, which runs the Claude Code CLI on your own Claude subscription. Never enable for real users. |
| `HISAB_CLAUDE_CODE_MODEL` | Model for `claude-code`. Default `claude-haiku-5-5`. |

### Settings screen

Settings (`/settings`) picks the brain (LLM) and the speech-to-text provider and model, sets daily and monthly spending caps in USD, and shows spend per day and per provider. Saved settings win over the environment variables; "Server default" goes back to them. When a cap is reached, AI calls stop until the next day or month (Dhaka time): typed notes fall back to the rule parser, voice to the browser transcript, and photos are refused with a logged issue. Caps count only calls with a known price, so Claude Code subscription calls are not counted.

API: `GET /api/settings/ai`, `PUT /api/settings/ai`, `GET /api/ai-usage/daily?days=30`.

Every AI call is written to the `llm_calls` table with tokens, latency and an estimated cost. See them at `GET /api/ai-usage` or on the Settings page. Prices live in `backend/hisab/ai/base.py`; a model with no known price shows no cost rather than a guess.

The Gemini and Soniox adapters are tested against mocked HTTP only. Run them once with a real key before relying on them.

## Compare providers

```bash
cd backend
../.venv/bin/python -m hisab.eval                    # rule parser only, free
../.venv/bin/python -m hisab.eval anthropic gemini   # needs keys; makes one paid call per case per provider
../.venv/bin/python -m hisab.eval anthropic --model claude-haiku-5-5 -v
HISAB_DEV_CLAUDE_CODE=1 ../.venv/bin/python -m hisab.eval claude-code -v   # your subscription, no API key
```

First live result (2026-11-20): `claude-code:claude-haiku-5-5` passed 18/18, about 3,800 input and 630 output tokens and 4.7 s per call. The same tokens through the API would cost about $0.0007 per call.

`backend/evals/gold.jsonl` holds 18 notes with the journal entries they must produce (or "ask" when the right answer is a question). The command prints accuracy, tokens, latency and cost per call for each provider. The expected entries have not yet been reviewed by an accountant; each case carries a `reviewed_by_accountant` field.

## Capture

- **Text**: `POST /api/orgs/{org}/capture`.
- **Voice**: `POST /api/orgs/{org}/capture/voice` (multipart `file`). The clip is stored first, then transcribed, then drafted.
- **Photo**: `POST /api/orgs/{org}/capture/image` (multipart `file`).

Each returns `{source, drafts}`: one draft per transaction found, however many there are. The original file is at `GET /api/orgs/{org}/sources/{id}/file`, and the Review and Journal screens play or show it next to the voucher.

A draft keeps its first proposal untouched in `drafts.proposal`; edits change `drafts.parsed`. Sources cannot be changed or deleted.

## Issue log

For diagnosing bugs. Two kinds of issue go into the `issues` table:

- **User reports**: every voucher and journal entry has a "সমস্যা জানান" button. The user types or speaks what is wrong. A spoken report keeps its clip even when transcription fails.
- **System errors**: failed speech-to-text, failed extraction, refused postings and unhandled exceptions are logged automatically.

Each issue stores a snapshot taken at that moment: the draft, its source and first proposal, the AI calls made for it, the journal entry and the audit trail.

- In the app: Issues page
- API: `GET /api/issues`, `POST /api/issues/{id}/resolve`
- Terminal: `cd backend && ../.venv/bin/python -m hisab.issues [--all] [--json]`

## Tests

```bash
cd backend && ../.venv/bin/python -m pytest -q
```

Tests never call an outside AI service. `tests/test_accounting.py` holds the accounting scenarios (a month of trading worked out by hand, every template, reversals, fiscal year boundary, paisa precision, isolation between organizations, randomized books checked against an independent model). `tests/test_mvp.py` covers split payments, many transactions per capture, flags, evidence, voice and photo capture, the issue log, the provider adapters and the database guards.

## Accounting checks

17 integrity checks recompute the books by a second route and look for states that must never happen. Examples: unbalanced entries, a trial balance that differs from the raw journal lines, a broken accounting equation, receivable and payable accounts that disagree with party dues, posted drafts without entries, reversals that don't cancel, entries outside a fiscal period. Warnings flag cash or wallets that went negative, overpaid parties and future-dated entries.

- In the app: Books → Checks
- API: `GET /api/orgs/{org}/checks`
- Every organization, for cron or CI: `cd backend && ../.venv/bin/python -m hisab.checks` (exits 1 on any error)

## Logs

Every event is one JSON line on stderr and in `logs/hisab.log` (rotates at 10 MB, keeps 5 files). This covers HTTP requests with timing and request ID, parsing, AI calls with tokens and latency, every draft step, postings, reversals, rejections, check results, and web app events sent to `POST /api/events`. The web app sends an `x-request-id` with each API call, so client lines, server lines and issues join on `request_id`.

```bash
tail -f logs/hisab.log | jq -c 'select(.level != "debug")'
grep '"event": "ledger.posted"' logs/hisab.log | jq '{number, total, transaction_type}'
```

Settings: `HISAB_LOG_LEVEL` (default `INFO`), `HISAB_LOG_FILE` (empty string turns off the file).

## Not built yet

- Login and roles. Until then the acting user is the `X-User-Id` header if it names a member of the organization, else the organization's accountant.
- A screen for manual journal vouchers and for editing split payments (both work through the API).
- VAT on purchases, item-level inventory, month-level period locks.

## Layout

- `backend/hisab/ledger.py`: the double-entry engine, the only code that writes journal tables
- `backend/hisab/migrations/`: schema plus database guards (balance, immutability, evidence, organization isolation)
- `backend/hisab/ai/`: provider interfaces, adapters, extraction prompt and schema, price table
- `backend/hisab/rules.py`, `numbers.py`: offline Bangla and Banglish parser
- `backend/hisab/vouchers.py`: clarifying questions and deterministic templates from a draft to journal lines
- `backend/hisab/capture.py`: capture, flags, clarify, edit, approve and reject workflow
- `backend/hisab/issues.py`: issue log
- `backend/hisab/storage.py`: evidence files
- `backend/hisab/reports.py`, `checks.py`, `adjust.py`: books, integrity checks, accountant adjustments
- `backend/hisab/eval.py`, `backend/evals/gold.jsonl`: provider evaluation
- `web/`: Next.js app (Home, Capture, Review, Books, Dues, Issues, Settings)
