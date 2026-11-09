"use client";
import { useEffect, useState } from "react";
import { useOrg } from "@/components/org";
import { api, JournalEntry } from "@/lib/api";
import { dateLabel, money, taka, TYPE_LABEL } from "@/lib/format";

const VIEWS = [
  ["journal", "Journal"], ["ledger", "Ledger"], ["tb", "Trial Balance"], ["pl", "Profit & Loss"], ["bs", "Balance Sheet"],
] as const;
type View = (typeof VIEWS)[number][0];

export default function Books() {
  const [view, setView] = useState<View>("journal");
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
            <button key={k} aria-pressed={view === k} onClick={() => setView(k)}>{label}</button>
          ))}
        </div>
      </div>
      {view === "journal" && <Journal />}
      {view === "ledger" && <Ledger />}
      {view === "tb" && <TrialBalance />}
      {view === "pl" && <ProfitLoss />}
      {view === "bs" && <BalanceSheet />}
    </>
  );
}

function Journal() {
  const { org, toast } = useOrg();
  const [rows, setRows] = useState<JournalEntry[] | null>(null);
  const load = () => org && api.journal(org.id).then(setRows);
  useEffect(() => { load(); }, [org]);
  if (!rows) return null;
  if (!rows.length) return <div className="group empty"><h3>জার্নাল খালি</h3>অনুমোদিত লেনদেন এখানে দেখাবে।</div>;

  async function reverse(e: JournalEntry) {
    if (!org || !confirm(`Reverse entry #${e.number}? A mirror entry will be posted today.`)) return;
    try { await api.reverse(org.id, e.id); toast(`#${e.number} রিভার্স হয়েছে`); load(); }
    catch (err) { toast((err as Error).message); }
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
              </td>
              <td className="r">
                {e.reverses_id ? <span className="muted small">reversal</span>
                  : e.is_reversed ? <span className="muted small">reversed</span>
                  : <button className="btn btn-plain" style={{ height: 24, fontSize: 13 }} onClick={() => reverse(e)}>Reverse</button>}
              </td>
            </tr>,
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
        <select className="field" style={{ maxWidth: 320 }} value={acc} onChange={(e) => setAcc(e.target.value)} aria-label="Account">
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
      <p className="muted">{dateLabel(pl.start)} – {dateLabel(pl.end)}</p>
      <Section title="Income" rows={pl.income} total={pl.total_income} />
      <Section title="Expenses" rows={pl.expenses} total={pl.total_expenses} />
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
  const equity = [...bs.equity, { id: "cp", name: "Current period profit", name_bn: "চলতি লাভ/ক্ষতি", balance: bs.current_profit }];
  return (
    <>
      <div className="toolbar"><Balanced ok={bs.balanced} /><span className="muted">As of {dateLabel(bs.as_of)}</span></div>
      <Section title="Assets" rows={bs.assets} total={bs.total_assets} />
      <Section title="Liabilities" rows={bs.liabilities} total={bs.total_liabilities} />
      <Section title="Equity" rows={equity} total={bs.total_equity} />
    </>
  );
}
