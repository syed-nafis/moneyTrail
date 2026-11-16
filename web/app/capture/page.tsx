"use client";
import { useState } from "react";
import { useOrg } from "@/components/org";
import { MicIcon, StopIcon } from "@/components/icons";
import { VoucherCard } from "@/components/voucher";
import { api, Draft } from "@/lib/api";
import { track } from "@/lib/log";
import { useSpeech } from "@/lib/speech";

const EXAMPLES = [
  "আজকে ২৫ হাজার টাকার সবজি বিক্রি করেছি, বিকাশে পেয়েছি",
  "রহিমকে ২০ হাজার টাকা দিলাম, আগের মাল কেনার বাকি",
  "দোকান ভাড়া ১৫ হাজার টাকা ক্যাশে দিলাম",
  "sumon er kache 8 hajar takar chal baki te bikri",
];

export default function Capture() {
  const { org, refreshPending } = useOrg();
  const [items, setItems] = useState<Draft[]>([]);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  async function send(t: string, source: "voice" | "text", example = false) {
    if (!org || !t.trim()) return;
    setBusy(true);
    setErr(null);
    const started = performance.now();
    track("capture.submit", { source, chars: t.trim().length, example });
    try {
      const d = await api.capture(org.id, t.trim(), source);
      track("capture.result", {
        draft_id: d.id, status: d.status, type: d.parsed.transaction_type, parser: d.parser,
        missing: d.parsed.missing.join(",") || null, ms: Math.round(performance.now() - started),
      });
      setItems((xs) => [d, ...xs]);
      refreshPending();
    } catch (e) {
      track("capture.error", { source, message: (e as Error).message });
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const speech = useSpeech((t) => send(t, "voice"));
  const update = (d: Draft) => setItems((xs) => xs.map((x) => (x.id === d.id ? d : x)));

  return (
    <>
      <header className="page-head">
        <div>
          <h1 className="large-title">বলুন কী হয়েছে</h1>
          <p className="subtitle">বাংলা, ইংরেজি বা বাংলিশ — যেভাবে স্বাভাবিক লাগে।</p>
        </div>
      </header>

      <div className="capture">
        <section className="speak" aria-label="Record a transaction">
          <div className="orb-wrap">
            <div className="orb-ring" style={{ ["--level" as any]: speech.listening ? 0.86 + speech.level * 0.3 : 0.86 }} />
            <button
              className={`orb ${speech.listening ? "listening" : ""}`}
              onClick={speech.toggle}
              disabled={!speech.supported || busy}
              aria-pressed={speech.listening}
              aria-label={speech.listening ? "Stop recording" : "Start recording"}
            >
              {speech.listening ? <StopIcon /> : <MicIcon />}
            </button>
          </div>
          <p className="prompt">
            {!speech.supported ? "এই ব্রাউজারে ভয়েস চলে না — নিচে লিখুন" : speech.listening ? "শুনছি…" : busy ? "বুঝে নিচ্ছি…" : "ট্যাপ করে বলুন"}
          </p>
          <div className="transcript" aria-live="polite">
            {speech.finalText}<span className="interim">{speech.interim}</span>
          </div>

          <form className="composer" onSubmit={(e) => { e.preventDefault(); send(text, "text"); setText(""); }}>
            <input className="field" value={text} onChange={(e) => setText(e.target.value)} placeholder="অথবা এখানে লিখুন…" aria-label="Type a transaction" />
            <button className="btn btn-primary" disabled={busy || !text.trim()}>পাঠান</button>
          </form>
          {err && <div className="error">{err}</div>}

          {items.length === 0 && (
            <div className="examples">
              <span className="muted small" style={{ textAlign: "left" }}>যেমন:</span>
              {EXAMPLES.map((x) => (
                <button key={x} className="example" onClick={() => send(x, "text", true)} disabled={busy}>{x}</button>
              ))}
            </div>
          )}
        </section>

        <section className="thread" aria-label="Recorded transactions">
          {items.length === 0 ? (
            <div className="empty">
              <h3>এখনো কিছু বলা হয়নি</h3>
              বিক্রি, কেনা, খরচ, বাকি আদায় — যা ঘটেছে বলুন। হিসাব তৈরি করে এখানে দেখাব।
            </div>
          ) : (
            items.map((d) => (
              <div key={d.id} style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                <div className="said">
                  {d.source_text}
                  <span className="src">{d.source === "voice" ? "ভয়েস" : "লেখা"}</span>
                </div>
                <VoucherCard draft={d} onChange={update} />
              </div>
            ))
          )}
        </section>
      </div>
    </>
  );
}
