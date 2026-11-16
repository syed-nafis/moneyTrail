# Hisab AI — Architecture & Product Design

Date: 2026-11-10 · Status: Draft for review · Working name: Hisab AI (repo: `khoroch`)

## 1. Intent

Bangladeshi SME owners keep books in paper khata or in their heads. Their accountants re-key everything into Tally at month end. Hisab AI connects the two people:

> The owner **says** what happened (Bangla, Banglish or English, voice or text).
> The accountant **reviews** a ready double-entry voucher, with the original voice clip attached, and posts it.

Nobody in the market does this today. TallyKhata serves owners but has no double entry. TallyPrime serves accountants but has no AI, no Bangla voice, and owners never touch it. POS apps (HisabPlus, Hishab) are form-driven.

### Who it serves

| User | Job | Primary surface |
|---|---|---|
| SME owner / shop manager | Record sales, purchases, expenses, dues in seconds; know cash and baki | Mobile web, voice-first **Capture** |
| Accountant (in-house or outsourced, small to large clients) | Review, correct and post vouchers across many clients; close month; export / file | Desktop **Review queue** and **Books** |
| Auditor / reviewer | Trace any number back to the voice clip and the person who approved it | Read-only Books + audit trail |

### Success looks like

- Owner records a typical transaction in under 10 seconds, without knowing debit/credit.
- Accountant clears a day of vouchers for one client in under 5 minutes.
- Books always balance; every posted line traces back to its source and approver.

### Goals (MVP)

1. Voice and text capture in Bangla, Banglish and English, including spoken numbers (হাজার, লাখ, কোটি, সাড়ে, দেড়, আড়াই).
2. Clarifying questions when information is missing (payment method, party, amount).
3. Deterministic double-entry engine; posted entries are immutable; corrections by reversal.
4. Review queue with approve / edit / reject, batch approve, per-client.
5. Party (customer/supplier) ledgers with baki (due) tracking.
6. Books: Journal, General Ledger, Cash/Bank/MFS book, Trial Balance, P&L, Balance Sheet.
7. Multi-organization from day one (accountant switches clients).

### Non-goals (MVP)

- Payroll, fixed-asset depreciation, multi-currency, budgeting.
- Full inventory valuation (basic stock is Phase 2; see Pilot note).
- Direct NBR e-filing.
- Native mobile apps (responsive web / PWA first).

### Anti-goals (failure even if it "works")

- AI writes to the ledger directly, or a posted number silently changes.
- An unbalanced or unapproved entry ever reaches the books.
- Owner needs to understand debit/credit to use Capture.
- Data from one client is visible to, or used to prompt for, another client.
- The UI feels like Tally: dense grids, function-key menus, English-only jargon on owner screens.

## 2. Architecture

Modular monolith. One deployable backend, strict module boundaries, one Postgres database.

```
 ┌──────────────── Web app (Next.js, PWA) ────────────────┐
 │ Capture (voice/text)  Review queue  Books  Dashboard    │
 └───────────────┬────────────────────────────────────────┘
                 │ JSON/HTTPS
 ┌───────────────▼──────────── FastAPI backend ───────────────────────────┐
 │ capture ── speech (STT adapters) ── intelligence (parse → draft)        │
 │                                         │ structured Draft only         │
 │ review (queue, approve, edit, reject) ◄─┘                               │
 │      │ approved Draft                                                    │
 │      ▼                                                                   │
 │ LEDGER ENGINE (deterministic; the only writer of journal tables)        │
 │      │                                                                   │
 │ reports (journal, ledger, books, TB, P&L, BS)   parties (baki)          │
 │ orgs / auth / audit                             integrations (Tally XML)│
 └───────────────┬────────────────────────────────────────────────────────┘
                 ▼
            PostgreSQL  (+ DB-level guards: balance trigger, immutability trigger)
```

### Module rules

- **ledger** is the only module that inserts into `journal_entries` / `journal_lines`. It validates: balanced (sum debit = sum credit, > 0), every line one-sided and positive, accounts belong to the org and are active postable leaves, date in an open period. Posting is one DB transaction.
- **Postgres enforces the same invariants** as a second line of defence: deferred constraint trigger checks balance at commit; trigger blocks UPDATE/DELETE on posted entries and their lines.
- **intelligence** never touches the ledger. It returns a `Draft` (transaction type, party, amount, payment method, proposed lines, confidence, missing fields, questions).
- **reports** are read-only queries over journal lines. No book is stored twice.

### Intelligence pipeline

1. **Speech → text.** Adapter interface `SpeechToText.transcribe(audio, lang_hint)`. MVP uses the browser Web Speech API (`bn-BD`) for zero-cost prototyping; production adapter chosen after a Week-1 bake-off on real shop recordings (candidates: Soniox, Google Chirp, OpenAI, Deepgram). Raw audio is stored as an attachment of the transaction.
2. **Normalize.** Bangla digits → ASCII, spoken number words → amounts (`দেড় লাখ` → 150000, `সাড়ে তিন হাজার` → 3500, `25k`, `২৫ হাজার`). Deterministic, unit-tested.
3. **Parse.** Two-tier:
   - **Rule parser** (deterministic, offline, free): keyword lexicon for sale / purchase / expense / receipt from customer / payment to supplier / owner capital / owner drawing, payment methods (cash, bank, bKash, Nagad, Rocket, card), credit (বাকি/due), party names.
   - **LLM parser** (when rules are unsure or a key is configured): provider adapter, default Anthropic Claude with structured outputs; OpenAI adapter possible. Prompt receives only this org's chart of accounts and party list. Output validated against the Draft schema; invalid output is discarded, never "fixed up" silently.
4. **Map to accounts.** Transaction-type templates (deterministic) turn a Draft into journal lines using the org's account roles (`cash`, `bank`, `bkash`, `sales`, `ar`, `ap`, `inventory/purchases`, expense categories). The LLM picks a type and category; it does not invent account IDs.
5. **Clarify.** Missing required fields produce questions in the user's language. Answers merge into the same Draft.
6. **Review → post.** Draft becomes `ready_for_review`. Accountant (or owner, if org setting allows) approves; ledger posts. Later: auto-post for low-risk, high-confidence types under a per-org threshold.

### Draft state machine

`captured → needs_clarification ⇄ (answer) → ready_for_review → posted | rejected`
Posted entries are corrected by `reverse` (creates a mirror entry linked to the original) and a new draft.

### Data model (core)

`organizations, users, memberships(role: owner|accountant|viewer), accounts (chart of accounts, tree, role tag, normal balance), parties (customer|supplier|both), drafts (source text, audio ref, parsed JSON, status, confidence, questions), journal_entries (number, date, memo, status, source_draft_id, reverses_id, posted_by/at), journal_lines (account, party, debit, credit), fiscal_periods (open/closed), audit_log (actor, action, entity, before/after JSON)`.

Money is `NUMERIC(18,2)` in BDT. All tables carry `organization_id`; every query is org-scoped in the repository layer (Postgres row-level security added before multi-tenant SaaS launch).

### Standard chart of accounts (template)

Assets: Cash in Hand, Bank, bKash, Nagad, Rocket, Accounts Receivable, Inventory. Liabilities: Accounts Payable, Loan Payable, VAT Payable. Equity: Owner's Capital, Owner's Drawings, Retained Earnings. Income: Sales, Service Revenue, Other Income. Expenses: Purchases/COGS, Salary, Rent, Utilities (electricity, gas, water), Transport, Marketing, Mobile & Internet, Repairs, Bank & MFS charges, Miscellaneous. Each account has a `role` tag that templates map to.

## 3. Experience (Apple-like)

Design language: calm, white space, system font stack (`-apple-system, SF Pro, Inter, Hind Siliguri` for Bangla), large titles, translucent blurred nav bars, 12–20px radii, soft layered shadows, one accent colour (system blue) with semantic green/red only for money in/out. Light and dark mode. Motion is subtle (spring-like transitions, no bounce on data).

- **Capture** (owner, mobile-first): one large mic button, live transcript, conversation thread, voucher card that reads in plain language ("৳২৫,০০০ বিক্রি · bKash এ পেয়েছেন") with a toggle to show debit/credit. Clarifying questions show as tappable chips (Cash · Bank · bKash · Nagad).
- **Review** (accountant, desktop): client switcher, queue grouped by date, keyboard shortcuts (J/K move, A approve, E edit), play-clip button next to each voucher, batch approve.
- **Books**: segmented control for Journal / Ledger / Trial Balance / P&L / Balance Sheet; clean tables, tabular numbers, Bangla-style digit grouping (১২,৩৪,৫৬৭ / 12,34,567).
- **Home**: cash + bank + MFS balances, today's sales, receivables (baki) and payables, pending review count.

## 4. Decided vs left to builder

Decided (from the user's plan): Next.js frontend, Python FastAPI backend, PostgreSQL, modular monolith, accrual basis, human approval before posting at launch, organization ID everywhere, immutable posted entries, accounting expert in the loop, Green Grocery as pilot.

My calls (open to change):
- Both owner and accountant are first-class in the MVP; owner captures, accountant reviews.
- Voice moves from Phase 2 into the MVP.
- LLM provider behind an adapter, default Anthropic Claude; rule parser handles common cases offline so the product works (and tests run) without an API key.
- Plain SQL migrations with psycopg instead of an ORM: accounting invariants are clearer in SQL.
- Supabase Auth/Storage deferred; MVP uses simple session auth and local file storage behind interfaces.
- Inventory uses the periodic method: purchases post to Purchases; a stock count sets Inventory to the counted value and the difference goes to Stock Adjustment, so cost of goods sold = opening stock + purchases − purchase returns − closing stock. Until stock is counted, reports warn that every purchase is treated as sold. Perpetual (item-level) inventory is Phase 2.
- Year-end close posts one closing entry on the last day of the year: income and expenses to Retained Earnings, drawings to Owner's Capital (sole-proprietor treatment; companies and partnerships need a different target, to confirm with the accounting expert). The year is then locked; reopening reverses the closing entry. The next fiscal year opens automatically on its first entry. P&L ignores closing entries, so a closed year's P&L still shows its profit.
- Customer and supplier advances stay in the AR/AP control accounts (one ledger per party, as in Tally), but the balance sheet shows them as "Advances from Customers" (liability) and "Advances to Suppliers" (asset).
- Opening balances are one entry per organization; owner's capital is the difference between what the business owns and owes.
- Supported transaction types: sale, purchase, expense, receipt, payment, capital, drawing, other income, transfer, sales return, purchase return, loan received, loan repayment (with interest split), equipment purchase, VAT payment. Secondary amounts: discount on receipts and payments, VAT included in a sale, bank/MFS charge on any money movement.
- Expenses bought on credit post to Accounts Payable with the party, like Tally's Sundry Creditors. A separate "expenses payable" account is left for the accounting expert to decide.
- Depreciation is entered by the accountant as an amount (no automatic schedules yet).

Left to builder: STT vendor (after bake-off), hosting, exact Tally XML mapping, Mushak form details (needs accounting/VAT expert).
