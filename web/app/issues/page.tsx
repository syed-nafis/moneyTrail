"use client";
import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { api, Issue } from "@/lib/api";
import { useOrg } from "@/components/org";
import { ReportProblem } from "@/components/report";
import { track } from "@/lib/log";

/** Developer view: problems reported by users or raised by the system. */
export default function Issues() {
  const { toast } = useOrg();
  const [rows, setRows] = useState<Issue[] | null>(null);
  const [all, setAll] = useState(false);
  const [openId, setOpenId] = useState<string | null>(null);

  const load = useCallback(() => {
    api.issues(all ? "" : "open").then(setRows).catch((e) => toast(e.message));
  }, [all, toast]);
  useEffect(() => { load(); }, [load]);

  async function resolve(i: Issue) {
    const note = prompt("What was the cause or fix? (optional)") ?? null;
    if (note === null) return;
    track("issue.resolve", { issue_id: i.id });
    await api.resolveIssue(i.id, note);
    load();
  }

  return (
    <>
      <header className="page-head">
        <div>
          <h1 className="large-title">সমস্যা</h1>
          <p className="subtitle">ব্যবহারকারীর জানানো আর সিস্টেমের নিজের ধরা সমস্যা — প্রতিটির সাথে তখনকার পুরো অবস্থা সংরক্ষিত।</p>
        </div>
      </header>

      <div className="toolbar">
        <div className="segmented" role="group" aria-label="Filter">
          <button aria-pressed={!all} onClick={() => setAll(false)}>Open</button>
          <button aria-pressed={all} onClick={() => setAll(true)}>All</button>
        </div>
        <span className="spacer" />
        <ReportProblem label="নতুন সমস্যা জানান" />
      </div>

      <div className="group">
        {!rows ? null : rows.length === 0 ? (
          <div className="empty"><h3>কোনো খোলা সমস্যা নেই</h3>কিছু ভুল দেখলে যেকোনো ভাউচারের “সমস্যা জানান” থেকে লিখে বা বলে জানান।</div>
        ) : rows.map((i) => (
          <div key={i.id} className="issue">
            <div className="row" style={{ padding: 0, border: 0 }}>
              <span className={`issue-kind ${i.kind}`}>{i.kind === "user_report" ? "user report" : `system · ${i.stage}`}</span>
              <span className="small muted grow">
                {new Date(i.created_at).toLocaleString("en-GB")} · {i.organization_name ?? "—"}
                {i.request_id ? ` · request ${i.request_id}` : ""}{i.status === "resolved" ? " · resolved" : ""}
              </span>
              <button className="btn btn-plain" onClick={() => setOpenId(openId === i.id ? null : i.id)} aria-expanded={openId === i.id}>
                {openId === i.id ? "Hide" : "Details"}
              </button>
              {i.status === "open" && <button className="btn btn-plain" onClick={() => resolve(i)}>Resolve</button>}
            </div>
            <p style={{ margin: "8px 0 0" }}>{i.message}</p>
            {i.report_source_id && i.organization_id && (
              <audio className="evidence-audio" controls preload="none" src={api.sourceFile(i.organization_id, i.report_source_id)} aria-label="Spoken report" />
            )}
            {i.context.draft && (
              <p className="small muted" style={{ margin: "6px 0 0" }}>
                “{i.context.draft.source_text}” → {i.context.draft.parsed?.summary} [{i.context.draft.parser}]
              </p>
            )}
            {openId === i.id && <pre>{JSON.stringify(i.context, null, 2)}</pre>}
          </div>
        ))}
      </div>

      <p className="small muted" style={{ marginTop: 20 }}>AI calls and cost: <Link href="/settings">Settings</Link>.</p>
    </>
  );
}
