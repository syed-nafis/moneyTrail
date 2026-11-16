"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { useOrg } from "@/components/org";
import { MicIcon } from "@/components/icons";
import { api } from "@/lib/api";
import { taka } from "@/lib/format";

const DAY = ["রবি", "সোম", "মঙ্গল", "বুধ", "বৃহঃ", "শুক্র", "শনি"];

export default function Home() {
  const { org, pending } = useOrg();
  const [d, setD] = useState<any>(null);

  useEffect(() => {
    if (org) api.dashboard(org.id).then(setD).catch(() => setD(null));
  }, [org, pending]);

  if (!d) return null;
  const money = Number(d.cash) + Number(d.bank) + Number(d.mfs);
  const max = Math.max(1, ...d.sales_week.map((w: any) => Number(w.sales)));

  return (
    <>
      <header className="page-head">
        <div>
          <h1 className="large-title">আজকের হিসাব</h1>
          <p className="subtitle">{new Date(d.today).toLocaleDateString("bn-BD", { weekday: "long", day: "numeric", month: "long" })}</p>
        </div>
      </header>

      <section className="balances">
        <div className="balance balance-hero">
          <div className="muted">হাতে ও অ্যাকাউন্টে মোট টাকা</div>
          <div className="balance-amount num">{taka(money)}</div>
          <div className="split num">
            <span>ক্যাশ {taka(d.cash)}</span>
            <span>ব্যাংক {taka(d.bank)}</span>
            <span>বিকাশ/নগদ {taka(d.mfs)}</span>
          </div>
        </div>
        <Link href="/parties" className="balance">
          <div className="muted">কাস্টমারের কাছে পাওনা</div>
          <div className="balance-amount num in">{taka(d.receivables)}</div>
          {Number(d.customer_advances) > 0 && <div className="small muted">অগ্রিম পেয়েছেন {taka(d.customer_advances)}</div>}
        </Link>
        <Link href="/parties" className="balance">
          <div className="muted">সাপ্লায়ারকে দেনা</div>
          <div className="balance-amount num out">{taka(d.payables)}</div>
          {Number(d.supplier_advances) > 0 && <div className="small muted">অগ্রিম দিয়েছেন {taka(d.supplier_advances)}</div>}
        </Link>
      </section>

      <p className="group-title">এই মাস</p>
      <section className="group stats">
        <div className="stat"><div className="muted small">আজকের বিক্রি</div><div className="stat-value num">{taka(d.sales_today)}</div></div>
        <div className="stat"><div className="muted small">মাসের বিক্রি</div><div className="stat-value num">{taka(d.sales_month)}</div></div>
        <div className="stat"><div className="muted small">মাসের খরচ ও ক্রয়</div><div className="stat-value num">{taka(d.expenses_month)}</div></div>
        <div className="stat">
          <div className="muted small">মাসের লাভ</div>
          <div className={`stat-value num ${Number(d.profit_month) < 0 ? "out" : "in"}`}>{taka(d.profit_month)}</div>
          {d.stock_count_needed && (
            <Link href="/books?view=adjust" className="small stat-note">মজুদ গণনা বাকি — কেনা সব মাল বিক্রি ধরা হচ্ছে</Link>
          )}
        </div>
      </section>

      <p className="group-title">গত ৭ দিনের বিক্রি</p>
      <section className="group">
        <div className="bars" role="img" aria-label="Sales for the last seven days">
          {d.sales_week.map((w: any, i: number) => (
            <div className="bar" key={w.date} title={taka(w.sales)}>
              <div className={`bar-fill ${i === 6 ? "today" : ""}`} style={{ height: `${(Number(w.sales) / max) * 100}%` }} />
              <span className="bar-label">{i === 6 ? "আজ" : DAY[new Date(w.date).getDay()]}</span>
            </div>
          ))}
        </div>
      </section>

      <div className="cta-row">
        <Link href="/capture" className="btn btn-primary btn-lg"><MicIcon /> নতুন লেনদেন বলুন</Link>
        {pending > 0 && <Link href="/review" className="btn btn-lg">{pending}টি যাচাই বাকি</Link>}
      </div>
    </>
  );
}
