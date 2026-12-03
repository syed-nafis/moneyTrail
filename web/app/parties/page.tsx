"use client";
import { useEffect, useState } from "react";
import { useOrg } from "@/components/org";
import { api } from "@/lib/api";
import { taka } from "@/lib/format";

export default function Parties() {
  const { org } = useOrg();
  const [rows, setRows] = useState<any[] | null>(null);
  useEffect(() => { if (org) api.parties(org.id).then(setRows); }, [org]);
  if (!rows) return null;
  const owed = rows.filter((r) => Number(r.receivable) > 0).sort((a, b) => b.receivable - a.receivable);
  const owe = rows.filter((r) => Number(r.payable) > 0).sort((a, b) => b.payable - a.payable);
  const settled = rows.filter((r) => !Number(r.receivable) && !Number(r.payable));
  // Paid ahead: a customer with a negative receivable, or a supplier with a negative payable.
  const advances = rows.flatMap((r) => [
    ...(Number(r.receivable) < 0 ? [{ ...r, key: r.id + "c", advance: -r.receivable, who: "কাস্টমার অগ্রিম দিয়েছেন" }] : []),
    ...(Number(r.payable) < 0 ? [{ ...r, key: r.id + "s", advance: -r.payable, who: "সাপ্লায়ারকে অগ্রিম দেওয়া" }] : []),
  ]);

  const List = ({ items, field, cls, empty }: { items: any[]; field: string; cls: string; empty: string }) => (
    <div className="group">
      {items.length === 0 && <div className="row muted">{empty}</div>}
      {items.map((r) => (
        <div className="row" key={r.id}>
          <div className="brand-mark" style={{ background: "var(--fill)", color: "var(--ink)", fontSize: 14 }} aria-hidden>{r.name.slice(0, 1)}</div>
          <span className="grow">{r.name}<div className="small muted">{r.kind === "customer" ? "কাস্টমার" : "সাপ্লায়ার"}</div></span>
          <span className={`num ${cls}`} style={{ fontWeight: 600 }}>{taka(r[field])}</span>
        </div>
      ))}
    </div>
  );

  return (
    <>
      <header className="page-head">
        <div>
          <h1 className="large-title">বাকি ও দেনা</h1>
          <p className="subtitle">কে কত টাকা পাবে, কাকে কত দিতে হবে।</p>
        </div>
      </header>
      <p className="group-title">কাস্টমারের কাছে পাওনা</p>
      <List items={owed} field="receivable" cls="in" empty="কারো কাছে বাকি নেই।" />
      <p className="group-title">সাপ্লায়ারকে দেনা</p>
      <List items={owe} field="payable" cls="out" empty="কোনো দেনা নেই।" />
      {advances.length > 0 && (
        <>
          <p className="group-title">অগ্রিম</p>
          <div className="group">
            {advances.map((r) => (
              <div className="row" key={r.key}>
                <span className="grow">{r.name}<div className="small muted">{r.who}</div></span>
                <span className="num" style={{ fontWeight: 600 }}>{taka(r.advance)}</span>
              </div>
            ))}
          </div>
        </>
      )}
      {settled.length > 0 && (
        <>
          <p className="group-title">হিসাব মেটানো</p>
          <div className="group">{settled.map((r) => <div className="row" key={r.id}><span className="grow">{r.name}</span><span className="muted small">৳0</span></div>)}</div>
        </>
      )}
    </>
  );
}
