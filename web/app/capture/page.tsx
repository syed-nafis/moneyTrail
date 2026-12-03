"use client";
import { useEffect, useRef, useState } from "react";
import { Evidence } from "@/components/evidence";
import { CameraIcon, MicIcon, StopIcon } from "@/components/icons";
import { useOrg } from "@/components/org";
import { VoucherCard } from "@/components/voucher";
import { api, Captured, Draft, Health } from "@/lib/api";
import { track } from "@/lib/log";
import { Clip, useVoice } from "@/lib/speech";

const EXAMPLES = [
  "আজকে ২৫ হাজার টাকার সবজি বিক্রি করেছি, বিকাশে পেয়েছি",
  "রহিমকে ২০ হাজার টাকা দিলাম, আগের মাল কেনার বাকি",
  "দোকান ভাড়া ১৫ হাজার টাকা ক্যাশে দিলাম",
  "sumon er kache 8 hajar takar chal baki te bikri",
];
const SOURCE_LABEL: Record<string, string> = { voice: "ভয়েস", image: "ছবি", text: "লেখা" };

export default function Capture() {
  const { org, refreshPending } = useOrg();
  const [items, setItems] = useState<Captured[]>([]);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [health, setHealth] = useState<Health | null>(null);
  const photo = useRef<HTMLInputElement>(null);

  useEffect(() => { api.health().then(setHealth).catch(() => {}); }, []);

  /** Run one capture (typed, spoken or photographed) and add what it produced to the thread. */
  async function run(how: "text" | "voice" | "image", fn: () => Promise<Captured>, fields: Record<string, string | number | boolean> = {}) {
    if (!org) return;
    setBusy(how === "image" ? "ছবি পড়ছি…" : how === "voice" ? "শুনে বুঝে নিচ্ছি…" : "বুঝে নিচ্ছি…");
    setErr(null);
    const started = performance.now();
    track("capture.submit", { source: how, ...fields });
    try {
      const out = await fn();
      track("capture.result", {
        source: how, source_id: out.source.id, drafts: out.drafts.length, parser: out.drafts[0]?.parser,
        types: out.drafts.map((d) => d.parsed.transaction_type).join(","),
        asking: out.drafts.filter((d) => d.status === "needs_clarification").length,
        flagged: out.drafts.filter((d) => (d.parsed.flags ?? []).length).length, ms: Math.round(performance.now() - started),
      });
      setItems((xs) => [out, ...xs]);
      refreshPending();
    } catch (e) {
      track("capture.error", { source: how, message: (e as Error).message });
      setErr((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  const sendText = (t: string, example = false) =>
    t.trim() && run("text", () => api.capture(org!.id, t.trim(), "text"), { chars: t.trim().length, example });

  // With a server speech-to-text provider the clip is the input; the browser's recogniser is only a fallback.
  const liveText = !health?.stt;
  const voice = useVoice((clip: Clip | null, browserText: string) => {
    if (!org) return;
    if (clip) run("voice", () => api.captureVoice(org.id, clip.blob, browserText || undefined), { ms: clip.ms, bytes: clip.blob.size });
    else if (browserText) run("voice", () => api.capture(org.id, browserText, "voice"), { chars: browserText.length });
    else setErr("মাইক্রোফোন পাওয়া যায়নি — অনুমতি দিন অথবা লিখে দিন");
  }, liveText);

  const update = (d: Draft) =>
    setItems((xs) => xs.map((g) => ({ ...g, drafts: g.drafts.map((x) => (x.id === d.id ? { ...x, ...d } : x)) })));

  const prompt = busy ?? (!voice.supported ? "এই ব্রাউজারে ভয়েস চলে না — নিচে লিখুন" : voice.listening ? "শুনছি… শেষ হলে থামান" : "ট্যাপ করে বলুন");

  return (
    <>
      <header className="page-head">
        <div>
          <h1 className="large-title">বলুন কী হয়েছে</h1>
          <p className="subtitle">বাংলা, ইংরেজি বা বাংলিশ — একসাথে কয়েকটা লেনদেনও বলতে পারেন। রসিদের ছবিও দিতে পারেন।</p>
        </div>
      </header>

      <div className="capture">
        <section className="speak" aria-label="Record a transaction">
          <div className="orb-wrap">
            <div className="orb-ring" style={{ ["--level" as any]: voice.listening ? 0.86 + voice.level * 0.3 : 0.86 }} />
            <button
              className={`orb ${voice.listening ? "listening" : ""}`}
              onClick={voice.toggle}
              disabled={!voice.supported || !!busy}
              aria-pressed={voice.listening}
              aria-label={voice.listening ? "Stop recording" : "Start recording"}
            >
              {voice.listening ? <StopIcon /> : <MicIcon />}
            </button>
          </div>
          <p className="prompt">{prompt}</p>
          <div className="transcript" aria-live="polite">
            {voice.finalText}<span className="interim">{voice.interim}</span>
          </div>

          <div className="capture-tools">
            <input ref={photo} type="file" accept="image/jpeg,image/png,image/webp" capture="environment" hidden
              onChange={(e) => {
                const f = e.target.files?.[0];
                e.target.value = "";
                if (f && org) run("image", () => api.captureImage(org.id, f), { bytes: f.size, mime: f.type });
              }} />
            <button className="btn" onClick={() => photo.current?.click()} disabled={!!busy || voice.listening || health?.llm === false}
              title={health?.llm === false ? "ছবি পড়তে AI চালু থাকতে হবে" : undefined}>
              <CameraIcon /> রসিদের ছবি
            </button>
          </div>

          <form className="composer" onSubmit={(e) => { e.preventDefault(); sendText(text); setText(""); }}>
            <input className="field" value={text} onChange={(e) => setText(e.target.value)} placeholder="অথবা এখানে লিখুন…" aria-label="Type a transaction" />
            <button className="btn btn-primary" disabled={!!busy || !text.trim()}>পাঠান</button>
          </form>
          {err && <div className="error" role="alert">{err}</div>}
          {health?.cap_reached && <p className="small warn-text" style={{ padding: "6px 10px", borderRadius: 8 }}>AI খরচের {health.cap_reached === "daily" ? "দৈনিক" : "মাসিক"} সীমা পূর্ণ — সেটিংসে সীমা বাড়ান।</p>}
          {health && !health.llm && <p className="small muted">AI বন্ধ — নিয়ম-ভিত্তিক পার্সার একবারে একটি লেনদেন পড়ে।</p>}

          {items.length === 0 && (
            <div className="examples">
              <span className="muted small" style={{ textAlign: "left" }}>যেমন:</span>
              {EXAMPLES.map((x) => (
                <button key={x} className="example" onClick={() => sendText(x, true)} disabled={!!busy}>{x}</button>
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
            items.map(({ source, drafts }) => (
              <div key={source.id} style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                <div className="said">
                  {source.text ?? source.transcript ?? "(ছবি)"}
                  {source.file_path && <Evidence sourceId={source.id} kind={source.kind} compact />}
                  <span className="src">
                    {SOURCE_LABEL[source.kind] ?? source.kind}
                    {drafts.length > 1 && ` · ${drafts.length}টি লেনদেন পাওয়া গেছে`}
                  </span>
                </div>
                {drafts.map((d) => <VoucherCard key={d.id} draft={d} onChange={update} />)}
              </div>
            ))
          )}
        </section>
      </div>
    </>
  );
}
