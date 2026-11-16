"use client";
import { useEffect, useState } from "react";
import { Evidence } from "@/components/evidence";
import { useOrg } from "@/components/org";
import { ReportProblem } from "@/components/report";
import { api, Check, Checks as ChecksResult, JournalEntry, Period } from "@/lib/api";
import { track } from "@/lib/log";
import { dateLabel, money, taka, TYPE_LABEL } from "@/lib/format";

const VIEWS = [
  ["journal", "Journal"], ["ledger", "Ledger"], ["tb", "Trial Balance"], ["pl", "Profit & Loss"], ["bs", "Balance Sheet"], ["adjust", "Adjustments"], ["checks", "Checks"],
] as const;
type View = (typeof VIEWS)[number][0];

export default function Books() {
  const [view, setView] = useState<View>("journal");
  useEffect(() => {
    const v = new URLSearchParams(location.search).get("view");
    if (v && VIEWS.some(([k]) => k === v)) setView(v as View);
  }, []);
  return (
    <>
      <header className="page-head">
        <div>
          <h1 className="large-title">খাতা</h1>
          <p className="subtitle">সব রিপোর্ট একই জার্নাল থেকে তৈরি — কোনো সংখ্যা দুবার লেখা হয় না।</p>
        </div>
      </header>
      <div className="toolbar">
        <div className="segmented" role="group" aria-label="Book">
          {VIEWS.map(([k, label]) => (
            <button key={k} aria-pressed={view === k} onClick={() => { track("books.view", { view: k }); setView(k); }}>{label}</button>
          ))}
        </div>
      </div>
      {view === "journal" && <Journal />}
      {view === "ledger" && <Ledger />}
      {view === "tb" && <TrialBalance />}
      {view === "pl" && <ProfitLoss />}
      {view === "bs" && <BalanceSheet />}
      {view === "adjust" && <Adjustments />}
      {view === "checks" && <Checks />}
    </>
  );
}

function Journal() {
  const { org, toast } = useOrg();
  const [rows, setRows] = useState<JournalEntry[] | null>(null);
  const [shown, setShown] = useState<string | null>(null);     // entry whose evidence is open
  const load = () => org && api.journal(org.id).then(setRows);
  useEffect(() => { load(); }, [org]);
  if (!rows) return null;
  if (!rows.length) return <div className="group empty"><h3>জার্নাল খালি</h3>অনুমোদিত লেনদেন এখানে দেখাবে।</div>;

  async function reverse(e: JournalEntry) {
    if (!org || !confirm(`Reverse entry #${e.number}? A mirror entry will be posted today.`)) return;
    track("journal.reverse", { entry_id: e.id, number: e.number });
    try { await api.reverse(org.id, e.id); toast(`#${e.number} রিভার্স হয়েছে`); load(); }
    catch (err) { track("journal.reverse_error", { entry_id: e.id, message: (err as Error).message }); toast((err as Error).message); }
  }

  return (
    <div className="group scroll-x">
      <table className="table">
        <thead><tr><th>Date</th><th>Account</th><th className="r">Debit</th><th className="r">Credit</th></tr></thead>
        <tbody>
          {rows.map((e) => [
            <tr key={e.id} className="entry-head">
              <td className="num">{dateLabel(e.entry_date)}</td>
              <td colSpan={2}>
                <b>#{e.number}</b> {TYPE_LABEL[e.transaction_type] ?? e.transaction_type}
                <span className="muted"> {e.memo}</span>
                {e.posted_by_name && <span className="muted small"> · {e.posted_by_name}</span>}
                <button className="btn btn-plain" style={{ height: 24, fontSize: 13 }} aria-expanded={shown === e.id}
                  onClick={() => setShown(shown === e.id ? null : e.id)}>
                  {!e.has_file ? "সমস্যা?" : e.source_kind === "image" ? "ছবি" : "ভয়েস"}
                </button>
              </td>
              <td className="r">
                {e.reverses_id ? <span className="muted small">reversal</span>
                  : e.is_reversed ? <span className="muted small">reversed</span>
                  : <button className="btn btn-plain" style={{ height: 24, fontSize: 13 }} onClick={() => reverse(e)}>Reverse</button>}
              </td>
            </tr>,
            shown === e.id ? (
              <tr key={e.id + "ev"}><td /><td colSpan={3}>
                {e.has_file && e.source_id && <Evidence sourceId={e.source_id} kind={e.source_kind ?? "voice"} />}
                <div style={{ marginTop: 8 }}><ReportProblem entryId={e.id} /></div>
              </td></tr>
            ) : null,
            ...e.lines.map((l, i) => (
              <tr key={e.id + i}>
                <td />
                <td className={Number(l.credit) ? "indent" : ""}>
                  {l.account_name}{l.party_name ? <span className="muted"> — {l.party_name}</span> : null}
                </td>
                <td className="r num">{Number(l.debit) ? money(l.debit) : ""}</td>
                <td className="r num">{Number(l.credit) ? money(l.credit) : ""}</td>
              </tr>
            )),
          ])}
        </tbody>
      </table>
    </div>
  );
}

function Ledger() {
  const { org } = useOrg();
  const [accounts, setAccounts] = useState<any[]>([]);
  const [acc, setAcc] = useState<string>("");
  const [data, setData] = useState<any>(null);
  useEffect(() => {
    if (!org) return;
    api.accounts(org.id).then((a) => {
      const leaf = a.filter((x) => !x.is_group);
      setAccounts(leaf);
      setAcc(leaf.find((x) => x.role === "cash")?.id ?? leaf[0]?.id);
    });
  }, [org]);
  useEffect(() => { if (org && acc) api.ledger(org.id, acc).then(setData); }, [org, acc]);

  return (
    <>
      <div className="toolbar">
        <select className="field" style={{ maxWidth: 320 }} value={acc} onChange={(e) => { track("ledger.account", { account_id: e.target.value }); setAcc(e.target.value); }} aria-label="Account">
          {accounts.map((a) => <option key={a.id} value={a.id}>{a.code} · {a.name}</option>)}
        </select>
        {data && <span className="muted">Closing balance <b className="num" style={{ color: "var(--ink)" }}>{taka(data.closing)}</b></span>}
      </div>
      {data && (
        <div className="group scroll-x">
          <table className="table">
            <thead><tr><th>Date</th><th>Particulars</th><th className="r">Debit</th><th className="r">Credit</th><th className="r">Balance</th></tr></thead>
            <tbody>
              {data.lines.length === 0 && <tr><td colSpan={5} className="muted">No entries yet.</td></tr>}
              {data.lines.map((l: any, i: number) => (
                <tr key={i}>
                  <td className="num">{dateLabel(l.entry_date)}</td>
                  <td>#{l.number} {TYPE_LABEL[l.transaction_type] ?? l.transaction_type}{l.party_name ? ` — ${l.party_name}` : ""}<div className="small muted">{l.memo}</div></td>
                  <td className="r num">{Number(l.debit) ? money(l.debit) : ""}</td>
                  <td className="r num">{Number(l.credit) ? money(l.credit) : ""}</td>
                  <td className="r num">{money(l.balance)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}

function Balanced({ ok }: { ok: boolean }) {
  return <span className={`check ${ok ? "" : "bad"}`}>{ok ? "✓ Balanced" : "✕ Not balanced"}</span>;
}

function TrialBalance() {
  const { org } = useOrg();
  const [tb, setTb] = useState<any>(null);
  useEffect(() => { if (org) api.trialBalance(org.id).then(setTb); }, [org]);
  if (!tb) return null;
  return (
    <>
      <div className="toolbar"><Balanced ok={tb.balanced} /></div>
      <div className="group scroll-x">
        <table className="table">
          <thead><tr><th>Code</th><th>Account</th><th className="r">Debit</th><th className="r">Credit</th></tr></thead>
          <tbody>
            {tb.rows.map((r: any) => (
              <tr key={r.id}>
                <td className="num muted">{r.code}</td>
                <td>{r.name} <span className="muted small">{r.name_bn}</span></td>
                <td className="r num">{Number(r.debit_balance) ? money(r.debit_balance) : ""}</td>
                <td className="r num">{Number(r.credit_balance) ? money(r.credit_balance) : ""}</td>
              </tr>
            ))}
          </tbody>
          <tfoot><tr><td /><td>Total</td><td className="r num">{money(tb.total_debit)}</td><td className="r num">{money(tb.total_credit)}</td></tr></tfoot>
        </table>
      </div>
    </>
  );
}

function Section({ title, rows, total }: { title: string; rows: any[]; total: number | string }) {
  return (
    <>
      <p className="group-title">{title}</p>
      <div className="group">
        {rows.length === 0 && <div className="row muted">—</div>}
        {rows.map((r) => (
          <div className="row" key={r.id}>
            <span className="grow">{r.name} <span className="muted small">{r.name_bn}</span></span>
            <span className="num">{money(r.balance)}</span>
          </div>
        ))}
        <div className="statement-total"><span>Total {title.toLowerCase()}</span><span className="num">{money(total)}</span></div>
      </div>
    </>
  );
}

function ProfitLoss() {
  const { org } = useOrg();
  const [pl, setPl] = useState<any>(null);
  useEffect(() => { if (org) api.profitLoss(org.id).then(setPl); }, [org]);
  if (!pl) return null;
  const profit = Number(pl.net_profit);
  return (
    <>
      <div className="toolbar">
        <span className="muted">{dateLabel(pl.start)} – {dateLabel(pl.end)}</span>
        {pl.stock_count_needed && (
          <span className="check warn">! Stock not counted{pl.last_stock_count ? ` since ${dateLabel(pl.last_stock_count)}` : ""}: cost of sales counts every purchase as sold</span>
        )}
      </div>
      <Section title="Revenue" rows={pl.revenue} total={pl.total_revenue} />
      <Section title="Cost of sales" rows={pl.cost_of_sales} total={pl.total_cost_of_sales} />
      <div className="group" style={{ marginTop: 12 }}>
        <div className="statement-total" style={{ borderTop: 0 }}><span>Gross profit</span><span className="num">{taka(pl.gross_profit)}</span></div>
      </div>
      {pl.other_income.length > 0 && <Section title="Other income" rows={pl.other_income} total={pl.total_other_income} />}
      <Section title="Expenses" rows={pl.operating_expenses} total={pl.total_operating_expenses} />
      <div className="group" style={{ marginTop: 20 }}>
        <div className="statement-total" style={{ borderTop: 0, fontSize: 18 }}>
          <span>{profit >= 0 ? "Net profit" : "Net loss"}</span>
          <span className={`num ${profit >= 0 ? "in" : "out"}`}>{taka(Math.abs(profit))}</span>
        </div>
      </div>
    </>
  );
}

function BalanceSheet() {
  const { org } = useOrg();
  const [bs, setBs] = useState<any>(null);
  useEffect(() => { if (org) api.balanceSheet(org.id).then(setBs); }, [org]);
  if (!bs) return null;
  const equity = [
    ...bs.equity,
    ...(Number(bs.prior_unclosed_profit) ? [{ id: "pp", name: "Earlier years' profit (not closed)", name_bn: "আগের বছরের লাভ", balance: bs.prior_unclosed_profit }] : []),
    { id: "cp", name: `Profit this year (from ${dateLabel(bs.fiscal_year_start)})`, name_bn: "চলতি বছরের লাভ/ক্ষতি", balance: bs.current_profit },
  ];
  return (
    <>
      <div className="toolbar"><Balanced ok={bs.balanced} /><span className="muted">As of {dateLabel(bs.as_of)}</span></div>
      <Section title="Assets" rows={bs.assets} total={bs.total_assets} />
      <Section title="Liabilities" rows={bs.liabilities} total={bs.total_liabilities} />
      <Section title="Equity" rows={equity} total={bs.total_equity} />
    </>
  );
}

// Columns that hold identifiers (entry numbers, account codes), not money.
const PLAIN = /number|entry|reversal|original|account|lines|code|id/;

function cell(key: string, v: unknown): string {
  if (v === null || v === undefined) return "—";
  if (PLAIN.test(key) || typeof v === "boolean") return String(v);
  if (typeof v === "number" || (typeof v === "string" && /^-?\d+(\.\d+)?$/.test(v))) return money(v as string);
  return String(v);
}

function CheckRow({ c }: { c: Check }) {
  const cls = c.ok ? "" : c.severity === "error" ? "bad" : "warn";
  const cols = c.items.length ? Object.keys(c.items[0]) : [];
  return (
    <div className="check-row">
      <div className="row">
        <span className={`check ${cls}`} aria-label={c.ok ? "passed" : c.severity}>{c.ok ? "✓" : c.severity === "error" ? "✕" : "!"}</span>
        <span className="grow"><b>{c.title}</b><div className="small muted">{c.message}</div></span>
      </div>
      {!c.ok && c.items.length > 0 && (
        <div className="scroll-x check-items">
          <table className="table">
            <thead><tr>{cols.map((k) => <th key={k}>{k.replaceAll("_", " ")}</th>)}</tr></thead>
            <tbody>
              {c.items.map((it, i) => <tr key={i}>{cols.map((k) => <td key={k} className="num">{cell(k, it[k])}</td>)}</tr>)}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function Checks() {
  const { org } = useOrg();
  const [res, setRes] = useState<ChecksResult | null>(null);
  const [busy, setBusy] = useState(false);
  const run = async () => {
    if (!org) return;
    setBusy(true);
    try {
      const r = await api.checks(org.id);
      track("checks.view", { errors: r.errors, warnings: r.warnings, entries: r.entries });
      setRes(r);
    } finally { setBusy(false); }
  };
  useEffect(() => { run(); }, [org]);
  if (!res) return null;
  const failing = res.checks.filter((c) => !c.ok);
  const passing = res.checks.filter((c) => c.ok);
  const summary = res.errors ? `${res.errors} ${res.errors === 1 ? "error" : "errors"} in the books`
    : res.warnings ? `Books are correct · ${res.warnings} to look at` : "Books are correct";
  return (
    <>
      <div className="toolbar">
        <span className={`check ${res.errors ? "bad" : res.warnings ? "warn" : ""}`}>{res.errors ? "✕" : res.warnings ? "!" : "✓"} {summary}</span>
        <span className="muted small">{res.checks.length} checks over {res.entries} entries</span>
        <span className="spacer" />
        <button className="btn btn-plain" onClick={run} disabled={busy}>Run again</button>
      </div>
      {failing.length > 0 && (
        <>
          <p className="group-title">Needs attention</p>
          <div className="group">{failing.map((c) => <CheckRow key={c.code} c={c} />)}</div>
        </>
      )}
      <p className="group-title">Passed</p>
      <div className="group">{passing.map((c) => <CheckRow key={c.code} c={c} />)}</div>
    </>
  );
}

const OPENING_ROWS: [string, string][] = [
  ["cash", "Cash in hand"], ["bank", "Bank"], ["bkash", "bKash"], ["nagad", "Nagad"], ["rocket", "Rocket"],
  ["inventory", "Stock on hand"], ["fixed_assets", "Furniture & equipment"], ["loan", "Loans"], ["vat_payable", "VAT owed"],
];

function useAction() {
  const { toast } = useOrg();
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const run = async (name: string, fn: () => Promise<unknown>, done: string) => {
    setBusy(true); setErr(null);
    track(`adjust.${name}`);
    try { await fn(); toast(done); return true; }
    catch (e) { track(`adjust.${name}_error`, { message: (e as Error).message }); setErr((e as Error).message); return false; }
    finally { setBusy(false); }
  };
  return { busy, err, run };
}

// Local calendar date (toISOString would give the UTC date, a day behind in Dhaka before 6 am).
const today = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};

function Adjustments() {
  const { org } = useOrg();
  const [tick, setTick] = useState(0);
  const refresh = () => setTick((t) => t + 1);
  if (!org) return null;
  return (
    <div className="adjust">
      <StockCount org={org.id} tick={tick} onDone={refresh} />
      <Years org={org.id} tick={tick} onDone={refresh} />
      <Depreciation org={org.id} onDone={refresh} />
      <OpeningBalances org={org.id} onDone={refresh} />
    </div>
  );
}

function StockCount({ org, tick, onDone }: { org: string; tick: number; onDone: () => void }) {
  const [info, setInfo] = useState<any>(null);
  const [on, setOn] = useState(today());
  const [value, setValue] = useState("");
  const a = useAction();
  useEffect(() => { api.stock(org).then(setInfo); }, [org, tick]);
  return (
    <section>
      <p className="group-title">Stock count</p>
      <div className="group">
        <div className="row small muted">
          <span className="grow">Count the stock on the shelf at cost. The difference from the books goes to cost of sales.</span>
        </div>
        {info && (
          <div className="row">
            <span className="grow">Stock in the books <span className="muted small">{info.last_stock_count ? `last counted ${dateLabel(info.last_stock_count)}` : "never counted"}</span></span>
            <span className="num">{taka(info.book_value)}</span>
          </div>
        )}
        <form className="edit-grid" onSubmit={async (e) => {
          e.preventDefault();
          if (await a.run("stock_count", () => api.stockCount(org, on, value), "মজুদ গণনা সংরক্ষিত")) { setValue(""); onDone(); }
        }}>
          <label>Date<input className="field" type="date" value={on} onChange={(e) => setOn(e.target.value)} /></label>
          <label>Counted value (৳)<input className="field num" type="number" min="0" step="0.01" value={value} onChange={(e) => setValue(e.target.value)} required /></label>
          <label>&nbsp;<button className="btn btn-primary" disabled={a.busy || !value}>Save count</button></label>
        </form>
        {a.err && <div className="note out">{a.err}</div>}
      </div>
    </section>
  );
}

function Years({ org, tick, onDone }: { org: string; tick: number; onDone: () => void }) {
  const [rows, setRows] = useState<Period[]>([]);
  const a = useAction();
  useEffect(() => { api.periods(org).then(setRows); }, [org, tick]);
  const firstOpen = rows.find((p) => !p.is_closed);
  const lastClosed = [...rows].reverse().find((p) => p.is_closed);
  const label = (p: Period) => `${p.starts_on.slice(0, 4)}–${p.ends_on.slice(2, 4)}`;
  async function close(p: Period) {
    if (!confirm(`Close fiscal year ${label(p)}? Profit moves to Retained Earnings, drawings to Owner's Capital, and the year is locked.`)) return;
    if (await a.run("close_year", () => api.closeYear(org, p.id), `${label(p)} বন্ধ হয়েছে`)) onDone();
  }
  async function reopen(p: Period) {
    if (!confirm(`Reopen fiscal year ${label(p)}? The closing entry is reversed so you can post corrections.`)) return;
    if (await a.run("reopen_year", () => api.reopenYear(org, p.id), `${label(p)} আবার খোলা হয়েছে`)) onDone();
  }
  return (
    <section>
      <p className="group-title">Fiscal years</p>
      <div className="group">
        {rows.map((p) => (
          <div className="row" key={p.id}>
            <span className="grow">
              <b>FY {label(p)}</b> <span className="muted small">{dateLabel(p.starts_on)} – {dateLabel(p.ends_on)}</span>
              <div className="small muted">
                {p.is_closed ? "Closed" : "Open"} · profit <span className="num">{taka(p.net_profit)}</span>
                {!p.is_closed && p.pending_drafts > 0 && ` · ${p.pending_drafts} drafts waiting`}
                {!p.is_closed && p.stock_count_needed && " · stock not counted"}
              </div>
            </span>
            {p.id === firstOpen?.id && <button className="btn" disabled={a.busy} onClick={() => close(p)}>Close year</button>}
            {p.id === lastClosed?.id && <button className="btn btn-plain" disabled={a.busy} onClick={() => reopen(p)}>Reopen</button>}
          </div>
        ))}
        {a.err && <div className="note out">{a.err}</div>}
      </div>
    </section>
  );
}

function Depreciation({ org, onDone }: { org: string; onDone: () => void }) {
  const [on, setOn] = useState(today());
  const [amount, setAmount] = useState("");
  const a = useAction();
  return (
    <section>
      <p className="group-title">Depreciation</p>
      <div className="group">
        <form className="edit-grid" style={{ borderTop: 0 }} onSubmit={async (e) => {
          e.preventDefault();
          if (await a.run("depreciation", () => api.depreciation(org, on, amount), "অবচয় পোস্ট হয়েছে")) { setAmount(""); onDone(); }
        }}>
          <label>Date<input className="field" type="date" value={on} onChange={(e) => setOn(e.target.value)} /></label>
          <label>Amount (৳)<input className="field num" type="number" min="0" step="0.01" value={amount} onChange={(e) => setAmount(e.target.value)} required /></label>
          <label>&nbsp;<button className="btn" disabled={a.busy || !amount}>Post depreciation</button></label>
        </form>
        {a.err && <div className="note out">{a.err}</div>}
      </div>
    </section>
  );
}

function OpeningBalances({ org, onDone }: { org: string; onDone: () => void }) {
  const [on, setOn] = useState(today());
  const [vals, setVals] = useState<Record<string, string>>({});
  const [dues, setDues] = useState<{ role: "ar" | "ap"; party: string; amount: string }[]>([]);
  const a = useAction();
  const items = [
    ...OPENING_ROWS.filter(([k]) => Number(vals[k]) > 0).map(([role]) => ({ role, amount: vals[role] })),
    ...dues.filter((d) => d.party.trim() && Number(d.amount) > 0).map((d) => ({ role: d.role, amount: d.amount, party: d.party.trim() })),
  ];
  const owned = items.filter((i) => !["loan", "vat_payable", "ap"].includes(i.role)).reduce((t, i) => t + Number(i.amount), 0);
  const owed = items.filter((i) => ["loan", "vat_payable", "ap"].includes(i.role)).reduce((t, i) => t + Number(i.amount), 0);
  const setDue = (i: number, patch: Partial<(typeof dues)[number]>) => setDues(dues.map((d, j) => (j === i ? { ...d, ...patch } : d)));
  return (
    <section>
      <p className="group-title">Opening balances</p>
      <div className="group">
        <div className="row small muted"><span className="grow">What the business already had on the day it started using Hisab. Post once, dated on or before the first transaction. The difference becomes owner's capital.</span></div>
        <div className="edit-grid">
          <label>As of<input className="field" type="date" value={on} onChange={(e) => setOn(e.target.value)} /></label>
          {OPENING_ROWS.map(([k, label]) => (
            <label key={k}>{label} (৳)
              <input className="field num" type="number" min="0" step="0.01" value={vals[k] ?? ""} onChange={(e) => setVals({ ...vals, [k]: e.target.value })} />
            </label>
          ))}
        </div>
        {dues.map((d, i) => (
          <div className="edit-grid" key={i}>
            <label>Type
              <select className="field" value={d.role} onChange={(e) => setDue(i, { role: e.target.value as "ar" | "ap" })}>
                <option value="ar">Customer owes us</option><option value="ap">We owe supplier</option>
              </select>
            </label>
            <label>Name<input className="field" value={d.party} onChange={(e) => setDue(i, { party: e.target.value })} /></label>
            <label>Amount (৳)<input className="field num" type="number" min="0" step="0.01" value={d.amount} onChange={(e) => setDue(i, { amount: e.target.value })} /></label>
          </div>
        ))}
        <div className="row">
          <button className="btn btn-plain" onClick={() => setDues([...dues, { role: "ar", party: "", amount: "" }])}>Add a due</button>
        </div>
        <div className="row small">
          <span className="grow">Owns <b className="num">{taka(owned)}</b>, owes <b className="num">{taka(owed)}</b>, so owner's capital is <b className="num">{taka(owned - owed)}</b></span>
        </div>
        <div className="row" style={{ justifyContent: "flex-end" }}>
          <button className="btn btn-primary" disabled={a.busy || items.length === 0} onClick={async () => {
            if (await a.run("opening_balances", () => api.openingBalances(org, on, items), "প্রারম্ভিক জের পোস্ট হয়েছে")) { setVals({}); setDues([]); onDone(); }
          }}>Post opening balances</button>
        </div>
        {a.err && <div className="note out">{a.err}</div>}
      </div>
    </section>
  );
}
