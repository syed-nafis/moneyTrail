"use client";
import { useState } from "react";
import { api, ApiError, Draft, Flag } from "@/lib/api";
import { track } from "@/lib/log";
import { dateLabel, EXTRA_LABEL, INCOMING, METHOD_LABEL, money, ROLE_LABEL, taka, TYPE_LABEL } from "@/lib/format";
import { useOrg } from "./org";
import { ReportProblem } from "./report";

const STATUS: Record<Draft["status"], [string, string]> = {
  posted: ["posted", "খাতায় উঠেছে"],
  rejected: ["rejected", "বাতিল"],
  ready_for_review: ["review", "যাচাইয়ের অপেক্ষায়"],
  needs_clarification: ["clarify", "তথ্য দরকার"],
};

export function VoucherCard({
  draft, onChange, showLines = false, compact = false,
}: { draft: Draft; onChange: (d: Draft) => void; showLines?: boolean; compact?: boolean }) {
  const { org, refreshPending, toast } = useOrg();
  const [linesOpen, setLinesOpen] = useState(showLines);
  const [busy, setBusy] = useState(false);
  const [text, setText] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [confirmed, setConfirmed] = useState<Set<string>>(new Set());
  const [late, setLate] = useState<Flag[]>([]);      // flags the server raised at approval time
  const p = draft.parsed;
  const flags = [...(p.flags ?? []), ...late.filter((f) => !(p.flags ?? []).some((x) => x.code === f.code))];
  const blocking = flags.filter((f) => f.level === "block");
  const allConfirmed = blocking.every((f) => confirmed.has(f.code));
  const q = draft.status === "needs_clarification" ? p.questions[0] : undefined;
  const direction = p.transaction_type === "transfer" ? "" : INCOMING.has(p.transaction_type) ? "in" : "out";
  const open = draft.status === "ready_for_review" || draft.status === "needs_clarification";

  async function run(action: string, fn: () => Promise<Draft | void>, msg?: string, fields: Record<string, string> = {}) {
    if (!org) return;
    setBusy(true);
    setErr(null);
    track(`draft.${action}`, { draft_id: draft.id, type: p.transaction_type, ...fields });
    try {
      const next = await fn();
      if (next) onChange(next);
      if (msg) toast(msg);
      refreshPending();
    } catch (e) {
      track(`draft.${action}_error`, { draft_id: draft.id, message: (e as Error).message });
      if (e instanceof ApiError && e.flags.length) setLate(e.flags);   // the books changed: ask for a fresh yes
      else setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const answer = (value: string) =>
    q && run("answer", () => api.answer(org!.id, draft.id, q.field, value), undefined, { field: q.field, value });
  const approve = () =>
    run("approve", async () => {
      await api.approve(org!.id, draft.id, blocking.filter((f) => confirmed.has(f.code)).map((f) => f.code));
      return { ...draft, status: "posted" };
    }, "খাতায় পোস্ট হয়েছে", { confirmed: [...confirmed].join(",") });
  const reject = () => run("reject", () => api.reject(org!.id, draft.id), "বাতিল করা হয়েছে");

  return (
    <article className="voucher" aria-busy={busy}>
      <div className="voucher-top">
        <div className="voucher-kind">
          <span className={`dot ${direction}`} aria-hidden />
          {TYPE_LABEL[p.transaction_type] ?? p.transaction_type}
          <span className="muted">{dateLabel(p.entry_date)}</span>
          <span style={{ flex: 1 }} /><span className={`status-pill ${STATUS[draft.status][0]}`}>{STATUS[draft.status][1]}</span>
        </div>
        <div className={`voucher-amount num ${direction}`}>{p.amount != null ? taka(p.amount) : "৳ —"}</div>
        <div className="facts">
          {p.transaction_type === "transfer" && p.payment_method && p.transfer_to ? (
            <span className="fact">{METHOD_LABEL[p.payment_method]} থেকে <b>{METHOD_LABEL[p.transfer_to]}</b></span>
          ) : p.payments?.length ? (
            p.payments.map((x) => (
              <span key={x.method} className="fact">{METHOD_LABEL[x.method]} <b className="num">{taka(x.amount)}</b></span>
            ))
          ) : p.payment_method ? (
            <span className="fact">মাধ্যম <b>{METHOD_LABEL[p.payment_method]}</b></span>
          ) : null}
          {p.party && <span className="fact">পার্টি <b>{p.party}</b></span>}
          {p.expense_category && <span className="fact">খাত <b>{ROLE_LABEL["expense:" + p.expense_category]}</b></span>}
          {(["discount", "vat", "interest", "fee"] as const).map((k) => p[k] != null && Number(p[k]) > 0 && (
            <span key={k} className="fact">{EXTRA_LABEL[k]} <b className="num">{taka(p[k]!)}</b></span>
          ))}
          {!compact && draft.parser !== "rules" && <span className="fact muted">AI</span>}
        </div>
      </div>

      {q && (
        <div className="ask">
          <div className="ask-q">{q.text}</div>
          {q.options.length > 0 ? (
            <div className="ask-options">
              {q.options.map((o) => (
                <button key={o.value} className="chip" disabled={busy} onClick={() => answer(o.value)}>{o.label}</button>
              ))}
            </div>
          ) : (
            <form className="composer" style={{ marginTop: 0 }} onSubmit={(e) => { e.preventDefault(); if (text.trim()) answer(text); setText(""); }}>
              <input className="field" value={text} onChange={(e) => setText(e.target.value)}
                placeholder={q.field === "party" ? "নাম লিখুন" : "যেমন: ১৫ হাজার"} aria-label={q.text} autoFocus />
              <button className="btn btn-primary" disabled={busy || !text.trim()}>ঠিক আছে</button>
            </form>
          )}
        </div>
      )}

      {(p.corrections ?? []).map((c) => <div key={c} className="note">বলার সময় সংশোধন: {c}</div>)}
      {p.notes.map((n) => <div key={n} className="note">{n}</div>)}
      {open && flags.map((f) => (
        <label key={f.code} className={`flag ${f.level}`}>
          {f.level === "block" && draft.status === "ready_for_review" && (
            <input type="checkbox" checked={confirmed.has(f.code)} disabled={busy}
              onChange={(e) => { const n = new Set(confirmed); e.target.checked ? n.add(f.code) : n.delete(f.code); setConfirmed(n); }} />
          )}
          <span>{f.message}{f.level === "block" && draft.status === "ready_for_review" && <b> হ্যাঁ, ঠিক আছে — পোস্ট করুন।</b>}</span>
        </label>
      ))}
      {err && <div className="note out">{err}</div>}

      {linesOpen && p.lines.length > 0 && (
        <table className="lines">
          <thead><tr><th>Account</th><th className="amt">Debit</th><th className="amt">Credit</th></tr></thead>
          <tbody>
            {p.lines.map((l, i) => (
              <tr key={i}>
                <td>{ROLE_LABEL[l.role] ?? l.role}{l.party ? <span className="muted"> · {l.party}</span> : null}</td>
                <td className="amt num">{Number(l.debit) ? money(l.debit) : ""}</td>
                <td className="amt num">{Number(l.credit) ? money(l.credit) : ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <div className="voucher-actions">
        {p.lines.length > 0 && (
          <button className="btn btn-plain" onClick={() => { track("draft.lines_toggle", { open: !linesOpen }); setLinesOpen(!linesOpen); }} aria-expanded={linesOpen}>
            {linesOpen ? "এন্ট্রি লুকান" : "ডেবিট/ক্রেডিট দেখুন"}
          </button>
        )}
        <ReportProblem draftId={draft.id} />
        <span className="spacer" />
        {open && <button className="btn btn-danger" disabled={busy} onClick={reject}>বাতিল</button>}
        {draft.status === "ready_for_review" && (
          <button className="btn btn-primary" disabled={busy || !allConfirmed} onClick={approve}
            title={allConfirmed ? undefined : "উপরের সতর্কতাগুলো নিশ্চিত করুন"}>
            {blocking.length ? "নিশ্চিত করে পোস্ট" : "অনুমোদন ও পোস্ট"}
          </button>
        )}
      </div>
    </article>
  );
}
