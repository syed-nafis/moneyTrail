import { requestId, track } from "./log";

export type Money = number | string;

export type Question = { field: string; text: string; options: { value: string; label: string }[] };
export type ProposedLine = { role: string; debit: Money; credit: Money; party: string | null };
export type Parsed = {
  transaction_type: string;
  amount: Money | null;
  entry_date: string;
  payment_method: string | null;
  transfer_to: string | null;
  party: string | null;
  expense_category: string | null;
  discount: Money | null;
  vat: Money | null;
  interest: Money | null;
  fee: Money | null;
  description: string;
  confidence: number;
  notes: string[];
  missing: string[];
  questions: Question[];
  lines: ProposedLine[];
  summary: string;
};
export type Draft = {
  id: string;
  source: string;
  source_text: string;
  parsed: Parsed;
  parser: string;
  confidence: Money | null;
  status: "needs_clarification" | "ready_for_review" | "posted" | "rejected";
  created_at: string;
};
export type Org = { id: string; name: string };
export type JournalLine = {
  account_code: string; account_name: string; account_name_bn: string | null;
  party_name: string | null; debit: Money; credit: Money;
};
export type JournalEntry = {
  id: string; number: number; entry_date: string; memo: string | null; transaction_type: string;
  reverses_id: string | null; is_reversed?: boolean; draft_source?: string | null; lines: JournalLine[];
};
export type BalanceRow = {
  id: string; code: string; name: string; name_bn: string | null; type: string; role: string | null;
  debit: Money; credit: Money; balance: Money; debit_balance?: Money; credit_balance?: Money;
};

export type Check = {
  code: string; title: string; severity: "error" | "warning"; ok: boolean; message: string;
  items: Record<string, unknown>[];
};
export type Period = {
  id: string; starts_on: string; ends_on: string; is_closed: boolean; closed_at: string | null;
  net_profit: Money; stock_count_needed: boolean; pending_drafts: number;
};
export type Checks = { ok: boolean; errors: number; warnings: number; entries: number; checked_at: string; checks: Check[] };

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const rid = requestId();
  const method = init?.method ?? "GET";
  let res: Response;
  try {
    res = await fetch(`/api${path}`, {
      ...init,
      headers: { "content-type": "application/json", "x-request-id": rid, ...(init?.headers || {}) },
      cache: "no-store",
    });
  } catch (e) {
    track("api.network_error", { method, path, request_id: rid, message: (e as Error).message });
    throw e;
  }
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail ?? "");
    track("api.error", { method, path, status: res.status, request_id: rid, detail });
    throw new Error(detail || `Request failed (${res.status})`);
  }
  return body as T;
}

export const api = {
  orgs: () => call<Org[]>("/orgs"),
  demo: () => call<Org>("/demo", { method: "POST" }),
  health: () => call<{ ok: boolean; llm: boolean }>("/health"),
  dashboard: (o: string) => call<any>(`/orgs/${o}/dashboard`),
  capture: (o: string, text: string, source: "voice" | "text") =>
    call<Draft>(`/orgs/${o}/capture`, { method: "POST", body: JSON.stringify({ text, source }) }),
  drafts: (o: string, status = "needs_clarification,ready_for_review") =>
    call<Draft[]>(`/orgs/${o}/drafts?status=${status}`),
  answer: (o: string, id: string, field: string, value: string) =>
    call<Draft>(`/orgs/${o}/drafts/${id}/answer`, { method: "POST", body: JSON.stringify({ field, value }) }),
  edit: (o: string, id: string, patch: Record<string, unknown>) =>
    call<Draft>(`/orgs/${o}/drafts/${id}`, { method: "PATCH", body: JSON.stringify(patch) }),
  approve: (o: string, id: string) => call<JournalEntry>(`/orgs/${o}/drafts/${id}/approve`, { method: "POST" }),
  approveBatch: (o: string, ids: string[]) =>
    call<{ posted: string[]; failed: { id: string; error: string }[] }>(`/orgs/${o}/drafts/approve-batch`, {
      method: "POST", body: JSON.stringify({ ids }),
    }),
  reject: (o: string, id: string) => call<Draft>(`/orgs/${o}/drafts/${id}/reject`, { method: "POST" }),
  journal: (o: string) => call<JournalEntry[]>(`/orgs/${o}/journal`),
  reverse: (o: string, id: string) => call<JournalEntry>(`/orgs/${o}/journal/${id}/reverse`, { method: "POST", body: "{}" }),
  trialBalance: (o: string) => call<any>(`/orgs/${o}/trial-balance`),
  profitLoss: (o: string, start?: string, end?: string) =>
    call<any>(`/orgs/${o}/profit-loss?${new URLSearchParams({ ...(start ? { start } : {}), ...(end ? { end } : {}) })}`),
  balanceSheet: (o: string) => call<any>(`/orgs/${o}/balance-sheet`),
  accounts: (o: string) => call<any[]>(`/orgs/${o}/accounts`),
  ledger: (o: string, accountId: string) => call<any>(`/orgs/${o}/ledger/${accountId}`),
  parties: (o: string) => call<any[]>(`/orgs/${o}/parties`),
  checks: (o: string) => call<Checks>(`/orgs/${o}/checks`),
  openingBalances: (o: string, on: string, items: { role: string; amount: string; party?: string }[]) =>
    call<JournalEntry>(`/orgs/${o}/opening-balances`, { method: "POST", body: JSON.stringify({ on, items }) }),
  stock: (o: string) => call<{ book_value: Money; last_stock_count: string | null; stock_count_needed: boolean }>(`/orgs/${o}/stock`),
  stockCount: (o: string, on: string, value: string) =>
    call<{ entry: JournalEntry | null }>(`/orgs/${o}/stock-count`, { method: "POST", body: JSON.stringify({ on, value }) }),
  depreciation: (o: string, on: string, amount: string) =>
    call<JournalEntry>(`/orgs/${o}/depreciation`, { method: "POST", body: JSON.stringify({ on, amount }) }),
  periods: (o: string) => call<Period[]>(`/orgs/${o}/periods`),
  closeYear: (o: string, id: string) => call<{ profit: Money }>(`/orgs/${o}/periods/${id}/close`, { method: "POST" }),
  reopenYear: (o: string, id: string) => call<{ reopened: boolean }>(`/orgs/${o}/periods/${id}/reopen`, { method: "POST" }),
};
