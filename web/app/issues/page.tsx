"use client";
import { useCallback, useEffect, useState } from "react";
import { api, AiUsage, Issue } from "@/lib/api";
import { useOrg } from "@/components/org";
import { ReportProblem } from "@/components/report";
import { track } from "@/lib/log";

/** Developer view: problems reported by users or raised by the system, and what the AI calls cost. */
export default function Issues() {
  const { toast } = useOrg();
  const [rows, setRows] = useState<Issue[] | null>(null);
  const [usage, setUsage] = useState<AiUsage[]>([]);
  const [all, setAll] = useState(false);
  const [openId, setOpenId] = useState<string | null>(null);

  const load = useCallback(() => {
    api.issues(all ? "" : "open").then(setRows).catch((e) => toast(e.message));
    api.aiUsage().then(setUsage).catch(() => {});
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

      <p className="group-title">AI usage, last 30 days</p>
      <div className="group scroll-x">
        {usage.length === 0 ? <div className="empty">No AI calls yet.</div> : (
          <table className="table">
            <thead><tr><th>Provider</th><th>Task</th><th className="r">Calls</th><th className="r">Failed</th>
              <th className="r">Tokens in / out</th><th className="r">Avg ms</th><th className="r">Cost per call</th><th className="r">Total</th></tr></thead>
            <tbody>
              {usage.map((u) => (
                <tr key={u.provider + u.model + u.task}>
                  <td>{u.provider}:{u.model}</td><td>{u.task}</td>
                  <td className="r num">{u.calls}</td><td className="r num">{u.failed}</td>
                  <td className="r num">{u.input_tokens ?? "—"} / {u.output_tokens ?? "—"}</td>
                  <td className="r num">{u.avg_ms ?? "—"}</td>
                  <td className="r num">{u.cost_per_call != null ? `$${Number(u.cost_per_call).toFixed(5)}` : "price unknown"}</td>
                  <td className="r num">{u.cost_usd != null ? `$${Number(u.cost_usd).toFixed(4)}` : "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </>
  );
}
