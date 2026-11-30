"use client";
import { useCallback, useEffect, useState } from "react";
import { apiData, Json } from "@/lib/api";
import { inr } from "@/lib/format";
import { useRequireLogin } from "@/lib/session";
import { Empty, ErrorNote, Loading, Severity } from "@/components/ui";

export default function Budget() {
  const { token, ready, onError } = useRequireLogin();
  const [cats, setCats] = useState<string[]>([]);
  const [saved, setSaved] = useState<Record<string, string>>({});
  const [inputs, setInputs] = useState<Record<string, string>>({});
  const [analysis, setAnalysis] = useState<Json | null | undefined>(undefined);
  const [error, setError] = useState<unknown>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);

  const loadAnalysis = useCallback(async () => {
    if (!token) return;
    try { const j = await apiData("/analyze-me", { token }); setAnalysis(j ?? null); }
    catch (e) { if (!onError(e)) { setAnalysis(null); setError(e); } }
  }, [token]); // eslint-disable-line react-hooks/exhaustive-deps

  const loadLimits = useCallback(async () => {
    if (!token) return;
    try {
      const d = await apiData("/budget", { token });
      const s: Record<string, string> = {};
      Object.entries(d?.limits ?? {}).forEach(([k, v]) => { s[k] = Number(v).toFixed(2); });
      setCats(d?.categories ?? []); setSaved(s); setInputs(s);
    } catch (e) { if (!onError(e)) setError(e); }
  }, [token]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { void loadLimits(); void loadAnalysis(); }, [loadLimits, loadAnalysis]);

  const norm = (v: string) => { const t = v.trim(); return t === "" ? "" : Number.isFinite(Number(t)) ? String(Number(t)) : t; };
  const dirty = cats.some((c) => norm(inputs[c] ?? "") !== norm(saved[c] ?? ""));

  async function save() {
    setBusy(true); setError(null); setNote("");
    const limits: Record<string, string> = {};
    cats.forEach((c) => { const v = (inputs[c] ?? "").trim(); if (v) limits[c] = v; });
    try {
      await apiData("/budget", { token, method: "PUT", body: { limits } });
      setNote("Budget saved.");
      await loadLimits();
      setAnalysis(undefined); await loadAnalysis();
    } catch (e) { if (!onError(e)) setError(e); }
    finally { setBusy(false); }
  }

  if (!ready || !token) return <Loading />;
  const a = analysis ?? null;
  const spent: Record<string, number> = {};
  (a?.summary?.spend_by_category ?? []).forEach((c: Json) => { spent[c.category] = Number(c.amount); });
  const used: Record<string, number> = a?.limits_used ?? {};
  const alerts: Json[] = a?.alerts ?? [];

  return (
    <div className="space-y-4">
      <h1 className="h1">Budget</h1>
      <p className="text-sm text-muted">Set a monthly limit in rupees for any category. Categories you leave blank use the default limit, a fixed share of your monthly income. Spending comes from your simulated payments and manual entries.</p>
      <ErrorNote error={error} />
      {note && <p role="status" className="rounded-lg border border-ok/50 bg-ok/10 p-3 text-sm"><span aria-hidden>✓ </span>{note}</p>}
      {analysis === undefined ? <Loading label="Checking this month" /> : a === null ? (
        <Empty>No spending found yet. Add manual entries or make a simulated payment, then your limits are checked here.</Empty>
      ) : (
        <p className="text-sm text-muted">Month checked: <strong>{a.month}</strong>. {a.limit_basis ? `Limits are based on ${a.limit_basis}.` : ""}</p>
      )}
      <div className="card overflow-x-auto p-0">
        <table className="w-full text-left text-sm">
          <thead className="border-b border-line text-muted"><tr><th className="p-3">Category</th><th className="p-3">Spent</th><th className="p-3">Monthly limit (Rs)</th><th className="p-3">Status</th></tr></thead>
          <tbody>{cats.map((c) => {
            const s = spent[c] ?? 0, lim = used[c];
            const custom = saved[c] !== undefined;
            const over = lim !== undefined && s > lim;
            return (
              <tr key={c} className="border-b border-line last:border-0">
                <td className="p-3">{c}</td>
                <td className="p-3">{a ? inr(s) : "–"}</td>
                <td className="p-3"><input aria-label={`Monthly limit for ${c}`} inputMode="decimal" className="input max-w-[9rem]" placeholder={lim !== undefined ? String(lim) : "default"} value={inputs[c] ?? ""} onChange={(e) => setInputs({ ...inputs, [c]: e.target.value })} /></td>
                <td className="p-3">{!a || lim === undefined ? <span className="text-muted">–</span> : (
                  <span className={`chip ${over ? "border-bad text-bad" : "border-ok text-ok"}`}><span aria-hidden>{over ? "✕" : "✓"}</span>{over ? "Over limit" : "Within limit"}</span>)}
                  {a && lim !== undefined && <span className="ml-2 text-xs text-muted">{custom ? "your limit" : "default"} {inr(lim)}</span>}</td>
              </tr>);
          })}</tbody>
        </table>
      </div>
      <div className="flex items-center gap-3">
        <button className="btn-primary" onClick={save} disabled={busy || !dirty}>{busy ? "Saving…" : "Save budget"}</button>
        {dirty && <span className="text-sm text-warn"><span aria-hidden>! </span>Unsaved changes</span>}
      </div>
      {alerts.length > 0 && (
        <section className="card space-y-2" aria-label="Budget alerts">
          <h2 className="h2">Alerts from the budget module</h2>
          <ul className="space-y-2">{alerts.map((x, i) => <li key={i} className="flex flex-wrap items-center gap-2 text-sm"><Severity level={x.severity} /><span>{x.message}</span></li>)}</ul>
        </section>
      )}
    </div>
  );
}
