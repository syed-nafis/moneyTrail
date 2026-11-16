"use client";
import { useCallback, useEffect, useState } from "react";
import { Evidence } from "@/components/evidence";
import { useOrg } from "@/components/org";
import { VoucherCard } from "@/components/voucher";
import { api, Draft } from "@/lib/api";
import { track } from "@/lib/log";
import { EXTRA_LABEL, EXTRAS_FOR, METHOD_LABEL, taka, TYPE_LABEL } from "@/lib/format";

const TYPES = ["sale", "purchase", "expense", "receipt", "payment", "capital", "drawing", "other_income", "transfer",
  "sales_return", "purchase_return", "loan_received", "loan_repayment", "asset_purchase", "vat_payment"];

export default function Review() {
  const { org, refreshPending, toast } = useOrg();
  const [items, setItems] = useState<Draft[] | null>(null);
  const [sel, setSel] = useState<string | null>(null);
  const [checked, setChecked] = useState<Set<string>>(new Set());
  const [err, setErr] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!org) return;
    const list = await api.drafts(org.id);
    setItems(list);
    setSel((s) => (s && list.some((d) => d.id === s) ? s : list[0]?.id ?? null));
  }, [org]);

  useEffect(() => { load(); }, [load]);

  const current = items?.find((d) => d.id === sel) ?? null;

  const onChange = (d: Draft) => {
    if (d.status === "posted" || d.status === "rejected") {
      const idx = items!.findIndex((x) => x.id === d.id);
      const rest = items!.filter((x) => x.id !== d.id);
      setItems(rest);
      setSel(rest[Math.min(idx, rest.length - 1)]?.id ?? null);
    } else {
      setItems((xs) => xs!.map((x) => (x.id === d.id ? d : x)));
    }
  };

  async function edit(patch: Record<string, unknown>) {
    if (!org || !current) return;
    setErr(null);
    track("review.edit", { draft_id: current.id, fields: Object.keys(patch).join(",") });
    try { onChange({ ...current, ...(await api.edit(org.id, current.id, patch)) }); refreshPending(); }
    catch (e) { track("review.edit_error", { draft_id: current.id, message: (e as Error).message }); setErr((e as Error).message); }
  }

  async function approveChecked() {
    if (!org) return;
    const r = await api.approveBatch(org.id, [...checked]);
    track("review.batch_approve", { requested: checked.size, posted: r.posted.length, failed: r.failed.length });
    const confirm = r.failed.filter((x) => x.needs_confirmation).length;
    toast(`${r.posted.length}টি পোস্ট হয়েছে${confirm ? `, ${confirm}টি আলাদা করে নিশ্চিত করতে হবে` : ""}${r.failed.length - confirm ? `, ${r.failed.length - confirm}টি ব্যর্থ` : ""}`);
    setChecked(new Set());
    await load();
    refreshPending();
  }

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!items?.length || (e.target as HTMLElement).closest("input, select, textarea")) return;
      const i = items.findIndex((d) => d.id === sel);
      if (e.key === "j" || e.key === "ArrowDown") { setSel(items[Math.min(i + 1, items.length - 1)].id); e.preventDefault(); }
      if (e.key === "k" || e.key === "ArrowUp") { setSel(items[Math.max(i - 1, 0)].id); e.preventDefault(); }
      if (e.key === "a" && current?.status === "ready_for_review" && org) {
        if ((current.parsed.flags ?? []).some((f) => f.level === "block")) { toast("সতর্কতা আছে — টিক দিয়ে নিশ্চিত করে পোস্ট করুন"); return; }
        track("draft.approve", { draft_id: current.id, type: current.parsed.transaction_type, via: "keyboard" });
        api.approve(org.id, current.id).then(() => { onChange({ ...current, status: "posted" }); toast("খাতায় পোস্ট হয়েছে"); refreshPending(); })
          .catch((er) => setErr(er.message));
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  if (!items) return null;
  const ready = items.filter((d) => d.status === "ready_for_review");

  return (
    <>
      <header className="page-head">
        <div>
          <h1 className="large-title">যাচাই</h1>
          <p className="subtitle">AI-এর তৈরি এন্ট্রি দেখে অনুমোদন দিন। পোস্ট হওয়ার পর এন্ট্রি বদলানো যায় না, শুধু রিভার্স করা যায়।</p>
        </div>
      </header>

      {items.length === 0 ? (
        <div className="group empty"><h3>সব যাচাই শেষ</h3>নতুন লেনদেন এলে এখানে দেখাবে।</div>
      ) : (
        <div className="review">
          <div className="queue" role="listbox" aria-label="Pending vouchers">
            <div className="queue-head">
              <input type="checkbox" aria-label="Select all ready"
                checked={ready.length > 0 && ready.every((d) => checked.has(d.id))}
                onChange={(e) => setChecked(e.target.checked ? new Set(ready.map((d) => d.id)) : new Set())} />
              <span className="small muted grow" style={{ flex: 1 }}>{items.length}টি অপেক্ষায়</span>
              <button className="btn btn-primary" style={{ height: 30 }} disabled={checked.size === 0} onClick={approveChecked}>
                {checked.size || ""} পোস্ট
              </button>
            </div>
            {items.map((d) => (
              <div key={d.id} className="queue-item" role="option" aria-selected={d.id === sel} onClick={() => setSel(d.id)}>
                <input type="checkbox" aria-label="Select" disabled={d.status !== "ready_for_review"} checked={checked.has(d.id)}
                  onClick={(e) => e.stopPropagation()}
                  onChange={(e) => { const n = new Set(checked); e.target.checked ? n.add(d.id) : n.delete(d.id); setChecked(n); }} />
                <div style={{ minWidth: 0, flex: 1 }}>
                  <div style={{ display: "flex", justifyContent: "space-between", gap: 8 }}>
                    <b>{TYPE_LABEL[d.parsed.transaction_type]}</b>
                    <span className="num">{d.parsed.amount != null ? taka(d.parsed.amount) : "—"}</span>
                  </div>
                  <div className="queue-text">{d.parsed.description || d.source_text}</div>
                  {d.status === "needs_clarification" && <div className="small" style={{ color: "var(--warn)" }}>তথ্য দরকার</div>}
                  {(d.parsed.flags ?? []).some((f) => f.level === "block") && <div className="small" style={{ color: "var(--warn)" }}>নিশ্চিত করতে হবে</div>}
                </div>
              </div>
            ))}
          </div>

          {current && (
            <div>
              <div className="group" style={{ marginBottom: 16 }}>
                <div className="source-quote">
                  “{current.source_text}”
                  {current.has_file && current.source_id && <Evidence sourceId={current.source_id} kind={current.source_kind ?? "voice"} />}
                </div>
                <div className="row small muted">
                  <span className="grow">
                    {current.source === "voice" ? "ভয়েস থেকে" : current.source === "image" ? "ছবি থেকে" : "লেখা থেকে"} · {current.parser === "rules" ? "নিয়ম-ভিত্তিক পার্সার" : `AI (${current.parser})`}
                    {(current.source_drafts ?? 1) > 1 && ` · এই নোটের ${current.source_drafts}টি লেনদেনের ${current.segment_index + 1} নম্বর`}
                  </span>
                  <span className="num">আস্থা {Math.round(Number(current.confidence ?? 0) * 100)}%</span>
                </div>
              </div>
              <VoucherCard key={current.id + current.status + JSON.stringify(current.parsed.lines) + (current.parsed.flags ?? []).map((f) => f.code).join()}
                draft={current} onChange={(d) => onChange({ ...current, ...d })} showLines />
              <p className="group-title">সংশোধন</p>
              <div className="group">
                <div className="edit-grid">
                  <label>ধরন
                    <select className="field" value={current.parsed.transaction_type} onChange={(e) => edit({ transaction_type: e.target.value })}>
                      {current.parsed.transaction_type === "unknown" && <option value="unknown">—</option>}
                      {TYPES.map((t) => <option key={t} value={t}>{TYPE_LABEL[t]}</option>)}
                    </select>
                  </label>
                  <label>টাকা
                    <input className="field num" type="number" min="0" step="0.01" defaultValue={current.parsed.amount ?? ""} key={"a" + current.id + current.parsed.amount}
                      onBlur={(e) => e.target.value && Number(e.target.value) !== Number(current.parsed.amount) && edit({ amount: e.target.value })} />
                  </label>
                  <label>মাধ্যম
                    <select className="field" value={current.parsed.payment_method ?? ""} onChange={(e) => edit({ payment_method: e.target.value || null })}>
                      <option value="">—</option>
                      {Object.entries(METHOD_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                    </select>
                  </label>
                  <label>পার্টি
                    <input className="field" defaultValue={current.parsed.party ?? ""} key={"p" + current.id + current.parsed.party}
                      onBlur={(e) => e.target.value !== (current.parsed.party ?? "") && edit({ party: e.target.value || null })} />
                  </label>
                  {(EXTRAS_FOR[current.parsed.transaction_type] ?? ["fee"]).map((k) => {
                    const v = (current.parsed as any)[k];
                    return (
                      <label key={k}>{EXTRA_LABEL[k]}
                        <input className="field num" type="number" min="0" step="0.01" defaultValue={v ?? ""} key={k + current.id + v}
                          onBlur={(e) => e.target.value !== String(v ?? "") && Number(e.target.value) !== Number(v ?? "") && edit({ [k]: e.target.value || null })} />
                      </label>
                    );
                  })}
                  <label>তারিখ
                    <input className="field" type="date" value={current.parsed.entry_date} onChange={(e) => edit({ entry_date: e.target.value })} />
                  </label>
                </div>
                {err && <div className="note out">{err}</div>}
              </div>
              <p className="small muted" style={{ marginTop: 14 }}>
                <span className="kbd">J</span> <span className="kbd">K</span> আগে/পরে · <span className="kbd">A</span> অনুমোদন
              </p>
            </div>
          )}
        </div>
      )}
    </>
  );
}
