"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api, apiData, Json } from "@/lib/api";
import { inr, pct } from "@/lib/format";
import { useRequireLogin } from "@/lib/session";
import { Empty, ErrorNote, Loading, Severity } from "@/components/ui";

function balanceOf(acc: Json): number | null {
  if (!acc) return null;
  if (acc.balance !== undefined && Number.isFinite(Number(acc.balance))) return Number(acc.balance);
  if (typeof acc.balance_paise === "number") return acc.balance_paise / 100;
  return null;
}

export default function Dashboard() {
  const { token, ready, user, onError } = useRequireLogin();
  const [me, setMe] = useState<Json>(null);
  const [analysis, setAnalysis] = useState<{ data: Json; meta: Json } | null | undefined>(undefined);
  const [analysisErr, setAnalysisErr] = useState<unknown>(null);
  const [rem, setRem] = useState<Json>(null);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    if (!token) return;
    let live = true;
    (async () => {
      try {
        const m = await apiData("/me", { token });
        if (live) setMe(m);
      } catch (e) { if (live && !onError(e)) setError(e); }
      try {
        const r = await apiData("/reminders", { token });
        if (live) setRem(r);
      } catch (e) { if (live && !onError(e)) setError(e); }
      try {
        const a = await api("/analyze-me", { token });
        if (live) setAnalysis({ data: a.data, meta: a.meta });
      } catch (e) {
        if (!live) return;
        if (onError(e)) return;
        setAnalysis(null); setAnalysisErr(e);
      }
    })();
    return () => { live = false; };
  }, [token]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!ready || !token) return <Loading />;
  const acc = me?.account;
  const a = analysis?.data;
  const s = a?.summary;
  const cats: Json[] = s?.spend_by_category ?? [];
  const trend: Json[] = a?.monthly_trend ?? [];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <h1 className="h1">Dashboard</h1>
        <p className="text-sm text-muted">Signed in as {user?.username}. All figures are SIMULATED.</p>
      </div>
      <ErrorNote error={error} />

      <section className="grid gap-4 sm:grid-cols-3" aria-label="Account summary">
        <div className="card"><p className="text-sm text-muted">Balance</p><p className="text-2xl font-bold">{balanceOf(acc) !== null ? inr(balanceOf(acc)) : "n/a"}</p><p className="text-xs text-muted">{acc?.account_number_masked ?? acc?.account_number ?? acc?.masked_account ?? ""}</p></div>
        <div className="card"><p className="text-sm text-muted">Spent in {a?.month ?? "latest month"}</p><p className="text-2xl font-bold">{s ? inr(s.total_spend) : "n/a"}</p></div>
        <div className="card"><p className="text-sm text-muted">Saved risk band</p><p className="text-2xl font-bold">{me?.saved_risk_band?.band ?? "Not set"}</p>{!me?.saved_risk_band && <Link className="text-sm underline" href="/invest">Take the questionnaire</Link>}</div>
      </section>

      {analysis === undefined && <Loading label="Analysing your spending" />}
      {analysis === null && analysisErr !== null && <ErrorNote error={analysisErr} />}
      {analysis && !a && <Empty>No completed payments yet, so there is nothing to analyse. Make a payment on the Pay page.</Empty>}

      {a && (
        <>
          <section className="grid gap-4 lg:grid-cols-2" aria-label="Charts">
            <div className="card">
              <h2 className="h2">Spend by category</h2>
              <div className="h-64" role="img" aria-label="Bar chart of spending by category">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={cats} layout="vertical" margin={{ left: 24 }}>
                    <CartesianGrid strokeDasharray="3 3" opacity={0.3} />
                    <XAxis type="number" tickFormatter={(v) => `${Math.round(v / 1000)}k`} />
                    <YAxis type="category" dataKey="category" width={130} tick={{ fontSize: 12 }} />
                    <Tooltip formatter={(v) => inr(v)} />
                    <Bar dataKey="amount" fill="rgb(var(--brand))" radius={[0, 4, 4, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
              <details className="mt-2 text-sm"><summary className="cursor-pointer text-muted">View as table</summary>
                <table className="mt-2 w-full text-left"><tbody>{cats.map((c) => <tr key={c.category}><td>{c.category}</td><td>{inr(c.amount)}</td><td>{pct(c.share_pct, 0)}</td></tr>)}</tbody></table>
              </details>
            </div>
            <div className="card">
              <h2 className="h2">Monthly trend</h2>
              {trend.length > 1 ? (
                <div className="h-64" role="img" aria-label="Line chart of monthly spend">
                  <ResponsiveContainer width="100%" height="100%">
                    <LineChart data={trend}>
                      <CartesianGrid strokeDasharray="3 3" opacity={0.3} />
                      <XAxis dataKey="month" /><YAxis tickFormatter={(v) => `${Math.round(v / 1000)}k`} />
                      <Tooltip formatter={(v) => inr(v)} />
                      <Line dataKey="spend" stroke="rgb(var(--brand))" strokeWidth={2} dot />
                    </LineChart>
                  </ResponsiveContainer>
                </div>
              ) : <Empty>Only one month of data so far.</Empty>}
              {a.forecast && (
                <p className="mt-2 text-sm">Forecast: spent {inr(a.forecast.spent_so_far)} so far; month-end projection {inr(a.forecast.projected_month_end_spend)} (confidence: {a.forecast.confidence}).</p>
              )}
              <p className="mt-1 text-xs text-muted">{analysis?.meta?.completed_payments_found} completed payments analysed. The payments history has outflows only, so income and savings figures may be missing.</p>
            </div>
          </section>

          <section className="grid gap-4 lg:grid-cols-2">
            <div className="card space-y-2" aria-label="Alerts">
              <h2 className="h2">Alerts</h2>
              {(a.alerts ?? []).length === 0 ? <Empty>No alerts.</Empty> :
                <ul className="space-y-2 text-sm">{a.alerts.map((x: Json, i: number) => <li key={i}><Severity level={x.severity} /> {x.message}</li>)}</ul>}
            </div>
            <div className="card space-y-2" aria-label="Tips">
              <h2 className="h2">Tips</h2>
              <ul className="list-disc space-y-1 pl-5 text-sm">{(a.tips ?? []).map((t: string, i: number) => <li key={i}>{t}</li>)}</ul>
              <p className="text-xs text-muted">{a.disclaimer}</p>
            </div>
          </section>
          {(a.recurring_payments ?? []).length > 0 && (
            <section className="card" aria-label="Recurring payments">
              <h2 className="h2">Recurring payments</h2>
              <ul className="mt-2 space-y-1 text-sm">{a.recurring_payments.map((r: Json, i: number) => <li key={i}>{r.merchant}: {inr(r.expected_amount)} {r.frequency}, next due {r.next_due_date}</li>)}</ul>
            </section>
          )}
        </>
      )}

      <section className="card" aria-label="Bills">
        <div className="flex items-center justify-between"><h2 className="h2">Bills</h2><Link className="text-sm underline" href="/alerts">All reminders</Link></div>
        {!rem ? <Loading /> : (
          <div className="mt-2 space-y-1 text-sm">
            {(rem.overdue ?? []).map((b: Json) => <p key={b.bill_id}><Severity level="high" /> {b.biller}: {inr(b.amount)} overdue since {b.due_date}</p>)}
            {(rem.upcoming ?? []).map((b: Json) => <p key={b.bill_id}><Severity level="low" /> {b.biller}: {inr(b.amount)} due {b.due_date}</p>)}
            {!(rem.overdue ?? []).length && !(rem.upcoming ?? []).length && <p className="text-muted">Nothing due in the next {rem.window_days ?? 7} days.</p>}
          </div>
        )}
      </section>
    </div>
  );
}
