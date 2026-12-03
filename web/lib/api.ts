import { requestId, track } from "./log";

export type Money = number | string;

export type Question = { field: string; text: string; options: { value: string; label: string }[] };
export type ProposedLine = { role: string; debit: Money; credit: Money; party: string | null };
export type Payment = { method: string; amount: Money };
/** Something a person must look at before posting. `block` needs an explicit yes. */
export type Flag = { code: string; level: "block" | "warn"; message: string; detail: Record<string, unknown> };
export type Parsed = {
  transaction_type: string;
  amount: Money | null;
  entry_date: string;
  payment_method: string | null;
  payments: Payment[];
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
  corrections: string[];
  flags: Flag[];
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
  source_id: string | null;
  segment_index: number;
  // only on queue rows
  source_kind?: "voice" | "image" | "text" | null;
  has_file?: boolean;
  source_drafts?: number;
};
export type Source = {
  id: string; kind: "voice" | "image" | "text" | "report"; file_path: string | null; mime: string | null;
  text: string | null; transcript: string | null; transcript_by: string | null;
};
export type Captured = { source: Source; drafts: Draft[] };
export type Issue = {
  id: string; organization_name: string | null; kind: "user_report" | "system_error"; stage: string; message: string;
  report_source_id: string | null; organization_id: string | null; draft_id: string | null; entry_id: string | null;
  context: Record<string, any>; request_id: string | null; status: "open" | "resolved"; created_at: string;
};
export type AiUsage = {
  provider: string; model: string; task: string; calls: number; failed: number; input_tokens: number | null;
  output_tokens: number | null; audio_seconds: Money | null; cost_usd: Money | null; cost_per_call: Money | null; avg_ms: Money | null;
};
export type Health = { ok: boolean; llm: boolean; llm_model: string | null; stt: boolean; stt_model: string | null; cap_reached: "daily" | "monthly" | null };
export type Provider = { name: string; label: string; models: string[]; available: boolean; dev_only?: boolean };
export type AiSettingsValues = {
  llm_provider: string | null; llm_model: string | null; stt_provider: string | null; stt_model: string | null;
  daily_cap_usd: Money | null; monthly_cap_usd: Money | null;
};
export type AiSettings = {
  settings: AiSettingsValues; updated_at: string | null;
  spend: { today_usd: Money; month_usd: Money; month_calls: number; month_unpriced_calls: number };
  cap_reached: "daily" | "monthly" | null;
  active: { llm: string | null; stt: string | null };
  llm_providers: Provider[]; stt_providers: Provider[];
  prices: { llm: Record<string, { input_per_m: string; output_per_m: string }>; stt_per_hour: Record<string, string> };
  llm_off_by_env: boolean;
};
export type DailyUsage = { day: string; calls: number; failed: number; cost_usd: Money };
export type Org = { id: string; name: string };
export type JournalLine = {
  account_code: string; account_name: string; account_name_bn: string | null;
  party_name: string | null; debit: Money; credit: Money;
};
export type JournalEntry = {
  id: string; number: number; entry_date: string; memo: string | null; transaction_type: string;
  reverses_id: string | null; is_reversed?: boolean; draft_source?: string | null; lines: JournalLine[];
  source_id?: string | null; source_kind?: Source["kind"] | null; has_file?: boolean; posted_by_name?: string | null;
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

/** An API refusal. `flags` is set when the server wants an explicit confirmation (HTTP 409). */
export class ApiError extends Error {
  constructor(message: string, public status: number, public flags: Flag[] = []) { super(message); }
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const rid = requestId();
  const method = init?.method ?? "GET";
  // A FormData body sets its own multipart content type.
  const json = init?.body instanceof FormData ? {} : { "content-type": "application/json" };
  let res: Response;
  try {
    res = await fetch(`/api${path}`, {
      ...init,
      headers: { ...json, "x-request-id": rid, ...(init?.headers || {}) } as HeadersInit,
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
    throw new ApiError(detail || `Request failed (${res.status})`, res.status, Array.isArray(body.flags) ? body.flags : []);
  }
  return body as T;
}

function form(fields: Record<string, Blob | string | undefined>): FormData {
  const f = new FormData();
  for (const [k, v] of Object.entries(fields)) {
    if (v === undefined || v === "") continue;
    if (v instanceof Blob) f.append(k, v, v.type.includes("mp4") ? "clip.m4a" : v.type.startsWith("image/") ? "photo" : "clip.webm");
    else f.append(k, v);
  }
  return f;
}

export const api = {
  orgs: () => call<Org[]>("/orgs"),
  demo: () => call<Org>("/demo", { method: "POST" }),
  health: () => call<Health>("/health"),
  dashboard: (o: string) => call<any>(`/orgs/${o}/dashboard`),
  capture: (o: string, text: string, source: "voice" | "text") =>
    call<Captured>(`/orgs/${o}/capture`, { method: "POST", body: JSON.stringify({ text, source }) }),
  captureVoice: (o: string, clip: Blob, transcript?: string) =>
    call<Captured>(`/orgs/${o}/capture/voice`, { method: "POST", body: form({ file: clip, transcript }) }),
  captureImage: (o: string, image: Blob) =>
    call<Captured>(`/orgs/${o}/capture/image`, { method: "POST", body: form({ file: image }) }),
  sourceFile: (o: string, sourceId: string) => `/api/orgs/${o}/sources/${sourceId}/file`,
  reportIssue: (o: string, message: string, about: { draft_id?: string; entry_id?: string } = {}) =>
    call<Issue>(`/orgs/${o}/issues`, { method: "POST", body: JSON.stringify({ message, ...about, page: location.pathname }) }),
  reportIssueVoice: (o: string, clip: Blob, transcript: string | undefined, about: { draft_id?: string; entry_id?: string } = {}) =>
    call<Issue>(`/orgs/${o}/issues/voice`, { method: "POST", body: form({ file: clip, transcript, ...about, page: location.pathname }) }),
  issues: (status: "open" | "" = "open") => call<Issue[]>(`/issues?status=${status}`),
  resolveIssue: (id: string, resolution: string) =>
    call<Issue>(`/issues/${id}/resolve`, { method: "POST", body: JSON.stringify({ resolution }) }),
  aiUsage: (days = 30) => call<AiUsage[]>(`/ai-usage?days=${days}`),
  aiUsageDaily: (days = 30) => call<DailyUsage[]>(`/ai-usage/daily?days=${days}`),
  aiSettings: () => call<AiSettings>("/settings/ai"),
  saveAiSettings: (changes: Partial<AiSettingsValues>) =>
    call<AiSettings>("/settings/ai", { method: "PUT", body: JSON.stringify(changes) }),
  drafts: (o: string, status = "needs_clarification,ready_for_review") =>
    call<Draft[]>(`/orgs/${o}/drafts?status=${status}`),
  answer: (o: string, id: string, field: string, value: string) =>
    call<Draft>(`/orgs/${o}/drafts/${id}/answer`, { method: "POST", body: JSON.stringify({ field, value }) }),
  edit: (o: string, id: string, patch: Record<string, unknown>) =>
    call<Draft>(`/orgs/${o}/drafts/${id}`, { method: "PATCH", body: JSON.stringify(patch) }),
  /** `acknowledge`: codes of the blocking flags the person has confirmed. */
  approve: (o: string, id: string, acknowledge: string[] = []) =>
    call<JournalEntry>(`/orgs/${o}/drafts/${id}/approve`, { method: "POST", body: JSON.stringify({ acknowledge }) }),
  approveBatch: (o: string, ids: string[]) =>
    call<{ posted: string[]; failed: { id: string; error: string; needs_confirmation?: boolean }[] }>(`/orgs/${o}/drafts/approve-batch`, {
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
