# Hisab AI — Execution Plan

Spec: `docs/superpowers/specs/2026-11-10-hisab-ai-design.md`

Each phase ends with something a real person can use. Team assumption: 3–4 people + accounting expert (part-time).

## Phase 0 — Foundation (week 1) ✅ started 2026-11-10
- [x] Repo, local Postgres script (`scripts/db.sh`), Python venv
- [x] Architecture + design doc
- [ ] Accounting expert signs off chart of accounts and transaction templates
- [ ] STT bake-off: record 50 real Green Grocery utterances (noise, Banglish, numbers); score vendors on word + amount accuracy
- [ ] Gold test set: 200 real transactions with expected journal lines (owned by accounting expert)

## Phase 1 — Ledger core (weeks 1–2) ✅ first slice built
- [x] Schema: orgs, users, memberships, accounts, parties, periods, drafts, journal, audit
- [x] DB guards: balance trigger, posted-entry immutability trigger
- [x] Ledger engine: validate, post, reverse; tests
- [x] Reports: trial balance, general ledger, P&L, balance sheet, party balances, dashboard
- [x] Accounting integrity checks (15) in API, Books → Checks, and `python -m hisab.checks` CLI
- [x] Accounting scenario tests incl. randomized books vs independent model
- [x] Structured JSON event log for server and web app events
- [x] Periodic inventory: stock counts, cost of goods sold, gross profit
- [x] Year-end close / reopen to Retained Earnings; next fiscal year opens automatically
- [x] Opening balances; customer/supplier advances on the balance sheet
- [x] Returns, discounts, VAT on sales, loans with interest, equipment and depreciation, bank/MFS charges
- [ ] Role checks on close/reopen and adjustments (needs auth)
- [ ] Accounting expert reviews transaction rules, closing treatment and chart of accounts

## Phase 2 — Capture & intelligence (weeks 2–4)
- [x] Bangla/Banglish amount normalizer (হাজার/লাখ/কোটি/সাড়ে/দেড়/আড়াই, Bangla digits)
- [x] Rule parser for 9 transaction types (incl. transfers) + payment methods + baki
- [x] Clarification loop (missing payment method / party / amount)
- [x] LLM parser adapter (Claude structured outputs) behind feature flag
- [ ] Measure parser on gold set; target ≥95% correct type+amount+method on gold set before pilot
- [ ] Server-side STT adapter for chosen vendor; store audio clip with draft

## MVP build, 2026-11-16 (audit follow-up)
- [x] Evidence: voice clips, photos and typed text stored as immutable sources; first AI proposal frozen
- [x] One capture yields one draft per transaction, any number
- [x] Split payments (part cash, part credit, several wallets)
- [x] Blocking flags that need an explicit yes; batch approve never posts a flagged draft
- [x] `LLMClient` / `SpeechToText` interfaces; Anthropic, Gemini, Soniox adapters; cost log (`llm_calls`)
- [x] Server-side voice capture with stored audio; receipt photo capture through a vision model
- [x] Issue log: typed or spoken user reports, automatic system errors, diagnostic snapshot
- [x] Eval harness and 18-case gold set (`python -m hisab.eval`)
- [x] Ledger guards: entry without lines, cross-organization lines, reversal date, far-future dates; Dhaka business date; actor on every posting
- [x] Manual journal voucher API
- [ ] Run Gemini and Soniox adapters against live keys; run the eval on both LLM providers
- [ ] Speech-to-text bake-off on 20 real shop clips, scored on amount, party and method
- [ ] Accountant reviews the gold set
- [ ] Screens for manual vouchers and split-payment editing
- [ ] Test recording on real phones (iOS Safari, Android Chrome)

## Phase 3 — Experience (weeks 3–5)
- [x] Next.js app shell, Apple-like design system, light/dark
- [x] Capture screen with voice (Web Speech API) and text
- [x] Review queue with approve / reject
- [x] Books: journal, ledger, trial balance, P&L, balance sheet
- [x] Home dashboard
- [x] Edit draft fields in review; batch approve; keyboard shortcuts (J/K/A)
- [x] Duplicate warning on capture; reversal from Journal
- [x] Client switcher (sidebar, shows when >1 org)
- [ ] Roles enforced in API (owner vs accountant posting rights)
- [ ] Auth (session login), PWA install

## Phase 4 — Internal pilot (weeks 6–8)
- [ ] Green Grocery: owner/staff capture for 2 weeks, team accountant reviews daily
- [ ] Track: capture time, correction rate, clarification rate, posting errors (must be 0)
- [ ] Baki reminders (SMS/WhatsApp) — top owner-requested feature hypothesis
- [ ] Tally XML export so accountants keep their filing workflow

## Phase 5 — Commercial SaaS (months 3–6)
- Row-level security, subscriptions (free owner tier + paid accountant seats), onboarding
- Mushak 6.3 VAT invoices and returns (with VAT expert), basic inventory, bank/MFS statement import + reconciliation, receipt OCR, WhatsApp voice-note capture, offline capture queue

## Exit criteria for pilot
- 0 unbalanced / unapproved / duplicate postings
- Trial balance = sum of ledgers, always (automated check: `python -m hisab.checks` nightly, 0 errors)
- ≥95% drafts need no line edits on gold set; median capture < 10 s
