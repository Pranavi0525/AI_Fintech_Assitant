"use client";
import { useCallback, useEffect, useState } from "react";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { apiData, Json } from "@/lib/api";
import { inr, pct } from "@/lib/format";
import { useRequireLogin } from "@/lib/session";
import { Empty, ErrorNote, Loading } from "@/components/ui";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

export default function Yearly() {
  const { token, ready, onError } = useRequireLogin();
  const [year, setYear] = useState(String(new Date().getFullYear()));
  const [data, setData] = useState<Json | null>(null);
  const [error, setError] = useState<unknown>(null);

  const load = useCallback(async () => {
    if (!token || !/^\d{4}$/.test(year)) return;
    setError(null); setData(null);
    try { setData(await apiData(`/yearly?year=${year}`, { token })); }
    catch (e) { if (!onError(e)) setError(e); }
  }, [token, year]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { void load(); }, [load]);

  if (!ready || !token) return <Loading />;
  const rows: Json[] = (data?.months ?? []).map((m: Json) => ({ ...m, label: MONTHS[Number(m.month.slice(5)) - 1] }));
  const t = data?.totals;
  const empty = data && t.income === 0 && t.spend === 0;
  return (
    <div className="space-y-4">
      <h1 className="h1">Yearly summary</h1>
      <div className="max-w-[10rem]"><label htmlFor="yr" className="label">Year</label>
        <input id="yr" type="number" min={2000} max={2100} className="input" value={year} onChange={(e) => setYear(e.target.value)} /></div>
      <ErrorNote error={error} />
      {!data && !error ? <Loading /> : null}
      {data && (empty ? <Empty>No income or spending recorded for {data.year}.</Empty> : (
        <>
          <section aria-label="Year totals" className="grid gap-3 sm:grid-cols-4">
            <div className="card"><p className="text-xs text-muted">Income</p><p className="h2">{inr(t.income)}</p></div>
            <div className="card"><p className="text-xs text-muted">Spent</p><p className="h2">{inr(t.spend)}</p></div>
            <div className="card"><p className="text-xs text-muted">Net saved</p><p className="h2">{inr(t.net_saved)}</p></div>
            <div className="card"><p className="text-xs text-muted">Savings rate</p><p className="h2">{t.savings_rate_pct === null ? "n/a (no income)" : pct(t.savings_rate_pct)}</p></div>
          </section>
          <div className="card">
            <h2 className="h2">Month by month</h2>
            <div className="h-64" role="img" aria-label="Bar chart of income and spending for each month">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={rows}><CartesianGrid strokeDasharray="3 3" opacity={0.3} /><XAxis dataKey="label" /><YAxis tickFormatter={(v) => `${Math.round(v / 1000)}k`} />
                  <Tooltip formatter={(v) => inr(v)} /><Legend />
                  <Bar dataKey="income" name="Income" fill="rgb(var(--ok))" /><Bar dataKey="spend" name="Spent" fill="rgb(var(--brand))" /></BarChart>
              </ResponsiveContainer>
            </div>
            <details className="mt-2 text-sm"><summary className="cursor-pointer text-muted">View as table</summary>
              <table className="mt-2 w-full text-left"><thead className="text-muted"><tr><th>Month</th><th>Income</th><th>Spent</th><th>Net saved</th><th>Savings rate</th></tr></thead>
                <tbody>{rows.map((m) => <tr key={m.month}><td>{m.label}</td><td>{inr(m.income)}</td><td>{inr(m.spend)}</td><td>{inr(m.net_saved)}</td><td>{m.savings_rate_pct === null ? "–" : pct(m.savings_rate_pct)}</td></tr>)}</tbody></table>
            </details>
          </div>
          <div className="card">
            <h2 className="h2">Where the money went</h2>
            {data.spend_by_category.length === 0 ? <p className="text-sm text-muted">No spending this year.</p> : (
              <table className="mt-2 w-full text-left text-sm"><tbody>{data.spend_by_category.map((c: Json) => <tr key={c.category}><td>{c.category}</td><td>{inr(c.amount)}</td><td>{pct(c.share_pct, 0)}</td></tr>)}</tbody></table>)}
            <p className="mt-2 text-xs text-muted">From {data.sources.manual_entries} manual entries and {data.sources.completed_payments} completed simulated payments. Payments without a category are listed as Uncategorised.</p>
          </div>
        </>
      ))}
    </div>
  );
}
