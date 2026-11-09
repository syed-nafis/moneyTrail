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

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api${path}`, {
    ...init,
    headers: { "content-type": "application/json", ...(init?.headers || {}) },
    cache: "no-store",
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.detail || `Request failed (${res.status})`);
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
};
