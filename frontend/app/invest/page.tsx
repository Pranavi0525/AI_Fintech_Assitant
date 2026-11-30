"use client";
import { FormEvent, useEffect, useState } from "react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { apiData, Json } from "@/lib/api";
import { pct } from "@/lib/format";
import { useRequireLogin } from "@/lib/session";
import { Empty, ErrorNote, Field, KeyValues, Loading } from "@/components/ui";

const DISCLAIMER = "Educational insights only, not licensed investment advice. Past performance does not guarantee future returns. This is not SEBI-registered advice.";

export default function Invest() {
  const { token, ready, onError } = useRequireLogin();
  const [questions, setQuestions] = useState<Json[] | null>(null);
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [band, setBand] = useState<string>("");
  const [rec, setRec] = useState<Json>(null);
  const [goal, setGoal] = useState<Json>(null);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [g, setG] = useState({ target_amount: "1000000", years: "5", current_savings: "0" });

  useEffect(() => {
    if (!token) return;
    (async () => {
      try {
        const q = await apiData("/risk-questions", { token });
        setQuestions(Array.isArray(q) ? q : q.questions ?? []);
        try { const s = await apiData("/risk-profile", { token }); if (s?.saved?.band) { setBand(s.saved.band); await loadRec(); } } catch { /* none saved */ }
      } catch (e) { if (!onError(e)) setError(e); }
    })();
  }, [token]); // eslint-disable-line react-hooks/exhaustive-deps

  async function loadRec() {
    try { setRec(await apiData("/recommend", { token, body: {} })); } catch (e) { if (!onError(e)) setError(e); }
  }

  async function submit(e: FormEvent) {
    e.preventDefault(); setError(null); setBusy(true);
    try {
      const r = await apiData("/risk-profile", { token, body: answers });
      setBand(r.band ?? r.risk_band ?? ""); await loadRec();
    } catch (err) { if (!onError(err)) setError(err); }
    finally { setBusy(false); }
  }

  async function plan(e: FormEvent) {
    e.preventDefault(); setError(null);
    try { setGoal(await apiData("/goal-plan", { token, body: { goal_amount: Number(g.target_amount), years: Number(g.years), current_savings: Number(g.current_savings) } })); }
    catch (err) { if (!onError(err)) setError(err); }
  }

  if (!ready || !token) return <Loading />;
  const alloc: Json[] = rec?.allocation ?? [];
  const complete = questions && questions.length > 0 && questions.every((q) => answers[String(q.key)]);

  return (
    <div className="space-y-6">
      <h1 className="h1">Investment insights</h1>
      <p className="text-sm text-muted">{DISCLAIMER}</p>
      <ErrorNote error={error} />

      <section className="card space-y-4" aria-label="Risk questionnaire">
        <h2 className="h2">Risk profile {band && <span className="chip">Your band: {band}</span>}</h2>
        {!questions ? <Loading /> : questions.length === 0 ? <Empty>No questions available.</Empty> : (
          <form onSubmit={submit} className="space-y-4">
            {questions.map((q, i) => {
              const qid = String(q.key);
              return (
                <fieldset key={qid} className="space-y-1">
                  <legend className="text-sm font-semibold">{i + 1}. {q.text ?? q.question}</legend>
                  {(q.options ?? []).map((o: Json) => (
                    <label key={o.code} className="flex items-center gap-2 text-sm">
                      <input type="radio" name={qid} value={o.code} checked={answers[qid] === o.code} onChange={() => setAnswers((a) => ({ ...a, [qid]: o.code }))} />
                      {o.label ?? o.text ?? o.code}
                    </label>
                  ))}
                </fieldset>
              );
            })}
            <button className="btn-primary" disabled={!complete || busy}>{busy ? "Working…" : "Get my profile"}</button>
          </form>
        )}
      </section>

      {rec && (
        <section className="card space-y-4" aria-label="Recommendation">
          <h2 className="h2">Suggested allocation ({rec.band})</h2>
          <div className="h-56" role="img" aria-label="Allocation by asset class">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={alloc.map((a) => ({ name: a.asset_class, pct: a.applied_pct }))}>
                <CartesianGrid strokeDasharray="3 3" stroke="rgb(var(--line))" /><XAxis dataKey="name" stroke="rgb(var(--muted))" /><YAxis unit="%" stroke="rgb(var(--muted))" /><Tooltip contentStyle={{ background: "rgb(var(--surface))", border: "1px solid rgb(var(--line))", color: "rgb(var(--ink))" }} />
                <Bar dataKey="pct" fill="rgb(var(--brand))" />
              </BarChart>
            </ResponsiveContainer>
          </div>
          <table className="w-full text-sm"><caption className="sr-only">Allocation table</caption>
            <thead><tr className="text-left"><th>Asset class</th><th>Share</th></tr></thead>
            <tbody>{alloc.map((a, i) => <tr key={i}><td>{a.asset_class}</td><td>{pct(a.applied_pct)}</td></tr>)}</tbody></table>
          {rec.allocation_rationale && <p className="text-sm">{typeof rec.allocation_rationale === "string" ? rec.allocation_rationale : JSON.stringify(rec.allocation_rationale)}</p>}
          <h3 className="font-semibold">Example funds (educational)</h3>
          <ul className="space-y-1 text-sm">
            {(rec.funds ?? []).map((f: Json, i: number) => (
              <li key={i}>{f.scheme_name}: {pct(f.weight_pct)}{typeof f.cagr_3y === "number" ? `, 3-year CAGR ${(f.cagr_3y * 100).toFixed(1)}% (past performance only, not a forecast)` : ""}</li>
            ))}
          </ul>
          {rec.data_as_of && <p className="text-xs text-muted">Data as of {String(rec.data_as_of)}</p>}
        </section>
      )}

      <section className="card space-y-3" aria-label="Goal planner">
        <h2 className="h2">Goal planner</h2>
        <form onSubmit={plan} className="grid gap-3 sm:grid-cols-4 sm:items-end">
          <Field label="Target (INR)" htmlFor="gt"><input id="gt" className="input" inputMode="numeric" value={g.target_amount} onChange={(e) => setG({ ...g, target_amount: e.target.value })} required /></Field>
          <Field label="Years" htmlFor="gy"><input id="gy" className="input" inputMode="numeric" value={g.years} onChange={(e) => setG({ ...g, years: e.target.value })} required /></Field>
          <Field label="Already saved" htmlFor="gs"><input id="gs" className="input" inputMode="numeric" value={g.current_savings} onChange={(e) => setG({ ...g, current_savings: e.target.value })} /></Field>
          <button className="btn-ghost">Plan</button>
        </form>
        {goal && <KeyValues data={goal} />}
      </section>
    </div>
  );
}
