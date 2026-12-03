"use client";
import { useState } from "react";
import { api } from "@/lib/api";
import { track } from "@/lib/log";
import { Clip, useVoice } from "@/lib/speech";
import { MicIcon, StopIcon } from "./icons";
import { useOrg } from "./org";

/**
 * "Something is wrong" — typed or spoken. Goes to the issue log with a snapshot of the
 * draft or entry it is about, so a developer can find the cause later.
 */
export function ReportProblem({ draftId, entryId, label = "সমস্যা জানান" }: { draftId?: string; entryId?: string; label?: string }) {
  const { org, toast } = useOrg();
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const about = { draft_id: draftId, entry_id: entryId };

  async function send(fn: () => Promise<unknown>, how: string) {
    setBusy(true);
    try {
      await fn();
      track("issue.reported", { how, draft_id: draftId, entry_id: entryId });
      toast("সমস্যাটি লগ করা হয়েছে — ধন্যবাদ");
      setText("");
      setOpen(false);
    } catch (e) {
      track("issue.report_error", { how, message: (e as Error).message });
      toast((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const voice = useVoice((clip: Clip | null, browserText: string) => {
    if (!org) return;
    if (clip) send(() => api.reportIssueVoice(org.id, clip.blob, browserText || undefined, about), "voice");
    else if (browserText) send(() => api.reportIssue(org.id, browserText, about), "voice_text");
    else toast("মাইক্রোফোন পাওয়া যায়নি — লিখে জানান");
  }, true);

  if (!open) {
    return <button className="btn btn-plain report-open" onClick={() => { track("issue.open", { draft_id: draftId, entry_id: entryId }); setOpen(true); }}>{label}</button>;
  }
  return (
    <form className="report" onSubmit={(e) => { e.preventDefault(); if (org && text.trim()) send(() => api.reportIssue(org.id, text.trim(), about), "text"); }}>
      <input className="field" value={text} onChange={(e) => setText(e.target.value)} autoFocus disabled={busy || voice.listening}
        placeholder={voice.listening ? "শুনছি… শেষ হলে থামান" : "কী ভুল হয়েছে? লিখুন বা মাইকে বলুন"} aria-label="Describe the problem" />
      {voice.supported && (
        <button type="button" className={`btn report-mic ${voice.listening ? "listening" : ""}`} onClick={voice.toggle} disabled={busy}
          aria-pressed={voice.listening} aria-label={voice.listening ? "Stop and send" : "Say what is wrong"}>
          {voice.listening ? <StopIcon /> : <MicIcon />}
        </button>
      )}
      <button className="btn btn-primary" disabled={busy || !text.trim()}>পাঠান</button>
      <button type="button" className="btn btn-plain" onClick={() => setOpen(false)} disabled={busy || voice.listening}>বাদ</button>
    </form>
  );
}
