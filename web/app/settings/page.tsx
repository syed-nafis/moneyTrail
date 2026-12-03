"use client";
import { useCallback, useEffect, useState } from "react";
import { useOrg } from "@/components/org";
import { AiSettings, AiSettingsValues, AiUsage, api, DailyUsage, Provider } from "@/lib/api";
import { track } from "@/lib/log";

const DAYS = [7, 30, 90];
const usd = (v: string | number | null | undefined, digits = 2) => (v == null ? "—" : `$${Number(v).toFixed(digits)}`);

/** Developer settings: which AI does what, spending caps, and what the calls have cost. */
export default function Settings() {
  const { toast } = useOrg();
  const [view, setView] = useState<AiSettings | null>(null);
  const [form, setForm] = useState<AiSettingsValues | null>(null);
  const [usage, setUsage] = useState<AiUsage[]>([]);
  const [daily, setDaily] = useState<DailyUsage[]>([]);
  const [days, setDays] = useState(30);
  const [saving, setSaving] = useState(false);

  const show = (v: AiSettings) => { setView(v); setForm(v.settings); };
  const load = useCallback(() => {
    api.aiSettings().then(show).catch((e) => toast(e.message));
    api.aiUsage(days).then(setUsage).catch(() => {});
    api.aiUsageDaily(days).then(setDaily).catch(() => {});
  }, [days, toast]);
  useEffect(() => { load(); }, [load]);

  if (!view || !form) return null;
  const set = (k: keyof AiSettingsValues, v: string | null) => setForm({ ...form, [k]: v === "" ? null : v });
  const changed = (Object.keys(form) as (keyof AiSettingsValues)[]).filter(
    (k) => String(form[k] ?? "") !== String(view.settings[k] ?? ""));

  async function save() {
    if (!form) return;
    setSaving(true);
    const changes = Object.fromEntries(changed.map((k) => [k, form[k]]));
    track("settings.save", { fields: changed.join(",") });
    try {
      show(await api.saveAiSettings(changes));
      toast("সেটিংস সংরক্ষিত");
    } catch (e) {
      toast((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  const llmProvider = view.llm_providers.find((p) => p.name === form.llm_provider);
  const priceKey = view.active.llm?.replace(/^claude-code:/, "anthropic:");
  const price = priceKey ? view.prices.llm[priceKey] : undefined;
  const maxDay = Math.max(0.0001, ...daily.map((d) => Number(d.cost_usd)));

  return (
    <>
      <header className="page-head">
        <div>
          <h1 className="large-title">সেটিংস</h1>
          <p className="subtitle">কোন AI কথা লেখায় রূপ দেবে, কোনটি লেনদেন বুঝবে, আর খরচের সীমা কত।</p>
        </div>
      </header>

      {view.cap_reached && (
        <div className="notice warn" role="alert">
          {view.cap_reached === "daily" ? "আজকের" : "এই মাসের"} খরচের সীমা পূর্ণ। AI বন্ধ: লেখা নোট নিয়ম-ভিত্তিক পার্সার পড়ছে, ভয়েস ব্রাউজারের লেখা ব্যবহার করছে, ছবি পড়া যাচ্ছে না। সীমা বাড়ালে আবার চালু হবে।
        </div>
      )}

      <p className="group-title">Spending</p>
      <section className="group stats">
        <Meter label="Today" spent={view.spend.today_usd} cap={view.settings.daily_cap_usd} />
        <Meter label="This month" spent={view.spend.month_usd} cap={view.settings.monthly_cap_usd} />
        <div className="stat"><div className="muted small">AI calls this month</div><div className="stat-value num">{view.spend.month_calls}</div></div>
        <div className="stat">
          <div className="muted small">Calls with no known price (e.g. subscription)</div>
          <div className="stat-value num">{view.spend.month_unpriced_calls}</div>
          {view.spend.month_unpriced_calls > 0 && <span className="small stat-note">Not counted in the caps</span>}
        </div>
      </section>

      <p className="group-title">Brain: reads the note and finds the transactions</p>
      <section className="group">
        {view.llm_off_by_env && <div className="row small muted">HISAB_LLM=off is set on the server, so no AI runs whatever is chosen here.</div>}
        <ProviderRow label="Provider" value={form.llm_provider} providers={view.llm_providers}
          offLabel="Off: rule parser only (free, one transaction per note)" onChange={(v) => set("llm_provider", v)} />
        <ModelRow value={form.llm_model} provider={llmProvider} onChange={(v) => set("llm_model", v)} id="llm-models" />
        {llmProvider?.dev_only && (
          <div className="row small warn-text">
            Testing only. Uses your own Claude subscription through the Claude Code CLI. A subscription is for your personal use, so never switch this on for real users. Each call takes a few seconds longer.
          </div>
        )}
        <div className="row small muted"><span className="grow">
          Running now: <b className="num">{view.active.llm ?? "rule parser"}</b>
          {price && <> · ${price.input_per_m} in / ${price.output_per_m} out per million tokens{view.active.llm?.startsWith("claude-code:") && " (API price, for comparison)"}</>}
        </span></div>
      </section>

      <p className="group-title">Speech to text: turns the voice clip into words</p>
      <section className="group">
        <ProviderRow label="Provider" value={form.stt_provider} providers={view.stt_providers} offValue="browser"
          offLabel="Browser only (free, Chrome or Edge, less accurate)" onChange={(v) => set("stt_provider", v)} />
        <ModelRow value={form.stt_model} provider={view.stt_providers.find((p) => p.name === form.stt_provider)}
          onChange={(v) => set("stt_model", v)} id="stt-models" />
        <div className="row small muted"><span className="grow">Running now: <b className="num">{view.active.stt ?? "browser speech recognition"}</b></span></div>
      </section>

      <p className="group-title">Spending caps (USD). When a cap is reached, AI stops until the next day or month.</p>
      <section className="group">
        <CapRow label="Daily cap" value={form.daily_cap_usd} onChange={(v) => set("daily_cap_usd", v)} />
        <CapRow label="Monthly cap" value={form.monthly_cap_usd} onChange={(v) => set("monthly_cap_usd", v)} />
      </section>

      <div className="toolbar" style={{ marginTop: 16 }}>
        <button className="btn btn-primary" onClick={save} disabled={saving || changed.length === 0}>সংরক্ষণ</button>
        {changed.length > 0 && <button className="btn btn-plain" onClick={() => setForm(view.settings)} disabled={saving}>বাদ</button>}
        <span className="small muted">
          {view.updated_at ? `Last changed ${new Date(view.updated_at).toLocaleString("en-GB")}` : ""}
        </span>
      </div>

      <div className="toolbar" style={{ marginTop: 28, marginBottom: 0 }}>
        <p className="group-title grow" style={{ margin: 0 }}>Usage</p>
        <div className="segmented" role="group" aria-label="Period">
          {DAYS.map((d) => <button key={d} aria-pressed={days === d} onClick={() => setDays(d)}>{d} days</button>)}
        </div>
      </div>
      <section className="group" style={{ marginTop: 8 }}>
        {daily.length === 0 ? <div className="empty">No AI calls in this period.</div> : (
          <div className="spend-bars" role="img" aria-label="Spend per day">
            {daily.map((d) => (
              <div key={d.day} className="spend-bar" title={`${d.day}: ${usd(d.cost_usd, 4)}, ${d.calls} calls${d.failed ? `, ${d.failed} failed` : ""}`}>
                <span style={{ height: `${Math.max(2, (Number(d.cost_usd) / maxDay) * 100)}%` }} className={d.failed ? "has-failed" : ""} />
              </div>
            ))}
          </div>
        )}
      </section>
      <section className="group scroll-x">
        {usage.length > 0 && (
          <table className="table">
            <thead><tr><th>Provider</th><th>Task</th><th className="r">Calls</th><th className="r">Failed</th>
              <th className="r">Tokens in / out</th><th className="r">Audio min</th><th className="r">Avg ms</th>
              <th className="r">Cost per call</th><th className="r">Total</th></tr></thead>
            <tbody>
              {usage.map((u) => (
                <tr key={u.provider + u.model + u.task}>
                  <td>{u.provider}:{u.model}</td><td>{u.task}</td>
                  <td className="r num">{u.calls}</td><td className="r num">{u.failed}</td>
                  <td className="r num">{u.input_tokens ?? "—"} / {u.output_tokens ?? "—"}</td>
                  <td className="r num">{u.audio_seconds != null ? (Number(u.audio_seconds) / 60).toFixed(1) : "—"}</td>
                  <td className="r num">{u.avg_ms ?? "—"}</td>
                  <td className="r num">{u.cost_per_call != null ? usd(u.cost_per_call, 5) : u.provider === "claude-code" ? "subscription" : "price unknown"}</td>
                  <td className="r num">{usd(u.cost_usd, 4)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </>
  );
}

function Meter({ label, spent, cap }: { label: string; spent: string | number; cap: string | number | null }) {
  const pct = cap != null && Number(cap) > 0 ? Math.min(100, (Number(spent) / Number(cap)) * 100) : null;
  return (
    <div className="stat">
      <div className="muted small">{label}</div>
      <div className="stat-value num">{usd(spent, 4)}</div>
      <div className="small muted">{cap != null ? `of ${usd(cap)} cap` : "no cap"}</div>
      {pct != null && <div className="meter" aria-label={`${Math.round(pct)}% of cap`}><span style={{ width: `${pct}%` }} className={pct >= 80 ? "high" : ""} /></div>}
    </div>
  );
}

function ProviderRow({ label, value, providers, onChange, offLabel, offValue = "off" }: {
  label: string; value: string | null; providers: Provider[]; onChange: (v: string | null) => void; offLabel: string; offValue?: string;
}) {
  return (
    <label className="row">
      <span className="grow">{label}</span>
      <select className="field settings-select" value={value ?? ""} onChange={(e) => onChange(e.target.value || null)}>
        <option value="">Server default (environment variables)</option>
        <option value={offValue}>{offLabel}</option>
        {providers.map((p) => (
          <option key={p.name} value={p.name} disabled={!p.available && p.name !== value}>
            {p.label}{p.available ? "" : p.dev_only ? " (needs HISAB_DEV_CLAUDE_CODE=1)" : " (no API key)"}
          </option>
        ))}
      </select>
    </label>
  );
}

function ModelRow({ value, provider, onChange, id }: { value: string | null; provider?: Provider; onChange: (v: string | null) => void; id: string }) {
  if (!provider) return null;
  return (
    <label className="row">
      <span className="grow">Model</span>
      <input className="field settings-select" list={id} value={value ?? ""} placeholder={`default (${provider.models[0]})`}
        onChange={(e) => onChange(e.target.value.trim() || null)} />
      <datalist id={id}>{provider.models.map((m) => <option key={m} value={m} />)}</datalist>
    </label>
  );
}

function CapRow({ label, value, onChange }: { label: string; value: string | number | null; onChange: (v: string | null) => void }) {
  return (
    <label className="row">
      <span className="grow">{label}</span>
      <input className="field settings-cap num" type="number" min="0" step="0.5" inputMode="decimal" placeholder="no cap"
        value={value ?? ""} onChange={(e) => onChange(e.target.value)} />
    </label>
  );
}
