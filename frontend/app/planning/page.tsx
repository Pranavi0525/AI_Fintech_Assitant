"use client";
import { FormEvent, useState } from "react";
import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api, Json } from "@/lib/api";
import { inr } from "@/lib/format";
import { ErrorNote, Field } from "@/components/ui";

const BRAND = "rgb(var(--brand))";
const WARN = "rgb(var(--warn))";
const compact = (v: number) => (v >= 1e7 ? `${(v / 1e7).toFixed(1)}Cr` : v >= 1e5 ? `${(v / 1e5).toFixed(1)}L` : v >= 1e3 ? `${Math.round(v / 1e3)}k` : String(v));
const tip = { background: "rgb(var(--surface))", border: "1px solid rgb(var(--line))", color: "rgb(var(--ink))" };
const CLASSES = ["Equity", "Debt", "Gold", "Cash", "Other"];
const TABS = [["sip", "SIP"], ["retire", "Retirement"], ["portfolio", "Portfolio"]] as const;
type Tab = (typeof TABS)[number][0];

function Stat({ label, value, tone }: { label: string; value: string; tone?: "ok" | "warn" }) {
  return <div className="card"><p className="text-xs text-muted">{label}</p><p className={`text-lg font-bold ${tone === "ok" ? "text-ok" : tone === "warn" ? "text-warn" : ""}`}>{value}</p></div>;
}
const num = (s: string) => Number(s.replace(/,/g, "").trim());

function Notes({ r }: { r: Json }) {
  return r ? <p className="text-xs text-muted">{r.convention} {r.disclaimer}</p> : null;
}

/* ------------------------------------------------------------------ SIP */
function SipTab() {
  const [f, setF] = useState({ monthly: "10000", annual_return_pct: "12", years: "10", step_up_pct: "0" });
  const [res, setRes] = useState<Json>(null);
  const [error, setError] = useState<unknown>(null);
  const [amts, setAmts] = useState(["5000", "10000", "15000"]);
  const [cmp, setCmp] = useState<Json>(null);
  const [cmpErr, setCmpErr] = useState<unknown>(null);

  async function run(e: FormEvent) {
    e.preventDefault(); setError(null);
    try { setRes(await api("/planning/sip", { body: { monthly: num(f.monthly), annual_return_pct: num(f.annual_return_pct), years: num(f.years), step_up_pct: num(f.step_up_pct || "0") } })); }
    catch (err) { setError(err); setRes(null); }
  }
  async function compare(e: FormEvent) {
    e.preventDefault(); setCmpErr(null);
    try { setCmp(await api("/planning/sip-compare", { body: { amounts: amts.filter((a) => a.trim()).map(num), annual_return_pct: num(f.annual_return_pct), years: num(f.years) } })); }
    catch (err) { setCmpErr(err); setCmp(null); }
  }
  return (
    <div className="space-y-6">
      <form onSubmit={run} className="card grid gap-3 sm:grid-cols-4" aria-label="SIP inputs">
        <Field label="Monthly SIP (INR)" htmlFor="s-m"><input id="s-m" className="input" inputMode="decimal" required value={f.monthly} onChange={(e) => setF({ ...f, monthly: e.target.value })} /></Field>
        <Field label="Assumed return (% per year)" htmlFor="s-r" hint="An assumption you choose, not a forecast."><input id="s-r" className="input" inputMode="decimal" required value={f.annual_return_pct} onChange={(e) => setF({ ...f, annual_return_pct: e.target.value })} /></Field>
        <Field label="Years" htmlFor="s-y"><input id="s-y" className="input" inputMode="numeric" required value={f.years} onChange={(e) => setF({ ...f, years: e.target.value })} /></Field>
        <Field label="Yearly step-up (%)" htmlFor="s-u" hint="Raise the SIP by this much every year."><input id="s-u" className="input" inputMode="decimal" value={f.step_up_pct} onChange={(e) => setF({ ...f, step_up_pct: e.target.value })} /></Field>
        <div className="flex flex-wrap gap-2 sm:col-span-4">
          <button className="btn-primary">Project my SIP</button>
          <button type="button" className="btn-ghost" onClick={compare}>Compare amounts below at the same return and years</button>
        </div>
      </form>
      <ErrorNote error={error} />
      {res && (
        <>
          <section className="grid gap-3 sm:grid-cols-3" aria-label="SIP result">
            <Stat label="You invest" value={inr(res.total_invested)} />
            <Stat label="Projected value" value={inr(res.future_value)} tone="ok" />
            <Stat label="Estimated gain" value={inr(res.estimated_gain)} />
          </section>
          <div className="card" aria-label="Invested versus projected value by year">
            <h2 className="h2">Invested vs projected value</h2>
            <div className="h-64" role="img" aria-label="Line chart of the amount invested and the projected value at the end of each year">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={res.yearly}>
                  <CartesianGrid strokeDasharray="3 3" stroke="rgb(var(--line))" />
                  <XAxis dataKey="year" stroke="rgb(var(--muted))" /><YAxis stroke="rgb(var(--muted))" width={56} tickFormatter={compact} />
                  <Tooltip contentStyle={tip} formatter={(v) => inr(v)} /><Legend />
                  <Line dataKey="invested" name="Invested" stroke={WARN} strokeWidth={2} dot={false} />
                  <Line dataKey="value" name="Projected value" stroke={BRAND} strokeWidth={2} dot />
                </LineChart>
              </ResponsiveContainer>
            </div>
          </div>
          <Notes r={res} />
        </>
      )}
      <form onSubmit={compare} className="card space-y-3" aria-label="Compare SIP amounts">
        <h2 className="h2">Compare monthly amounts</h2>
        <div className="grid gap-3 sm:grid-cols-4">
          {amts.map((a, i) => (
            <Field key={i} label={`Option ${i + 1} (INR / month)`} htmlFor={`c-${i}`}>
              <input id={`c-${i}`} className="input" inputMode="decimal" value={a} onChange={(e) => setAmts(amts.map((x, j) => (j === i ? e.target.value : x)))} />
            </Field>
          ))}
        </div>
        <div className="flex gap-2">
          {amts.length < 4 && <button type="button" className="btn-ghost" onClick={() => setAmts([...amts, "20000"])}>Add option</button>}
          {amts.length > 2 && <button type="button" className="btn-ghost" onClick={() => setAmts(amts.slice(0, -1))}>Remove last</button>}
          <button className="btn-primary">Compare</button>
        </div>
        <ErrorNote error={cmpErr} />
        {cmp && (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <caption className="sr-only">SIP amounts compared over {cmp.years} years at {cmp.annual_return_pct}% a year</caption>
              <thead><tr className="text-left"><th>Monthly</th><th>Invested</th><th>Projected value</th><th>Gain</th></tr></thead>
              <tbody>{cmp.options.map((o: Json, i: number) => (
                <tr key={i} className="border-t border-line"><td className="py-2">{inr(o.monthly)}</td><td>{inr(o.total_invested)}</td><td className="font-semibold">{inr(o.future_value)}</td><td>{inr(o.estimated_gain)}</td></tr>))}
              </tbody>
            </table>
            <p className="mt-2 text-xs text-muted">{cmp.convention} {cmp.disclaimer}</p>
          </div>
        )}
      </form>
    </div>
  );
}

/* ----------------------------------------------------------- Retirement */
function RetireTab() {
  const [f, setF] = useState({ current_age: "30", retirement_age: "60", life_expectancy: "85", monthly_expense_today: "50000", inflation_pct: "6", pre_return_pct: "11", post_return_pct: "7", current_corpus: "0", monthly_sip: "15000", step_up_pct: "0" });
  const [res, setRes] = useState<Json>(null);
  const [error, setError] = useState<unknown>(null);
  const set = (k: string) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value });
  async function run(e: FormEvent) {
    e.preventDefault(); setError(null);
    const body = Object.fromEntries(Object.entries(f).map(([k, v]) => [k, num(v || "0")]));
    try { setRes(await api("/planning/retirement", { body })); } catch (err) { setError(err); setRes(null); }
  }
  const fields: [string, string, string?][] = [
    ["current_age", "Your age now"], ["retirement_age", "Retire at age"], ["life_expectancy", "Plan until age"],
    ["monthly_expense_today", "Monthly expenses today (INR)"], ["inflation_pct", "Inflation (% per year)"],
    ["pre_return_pct", "Return before retirement (%)", "Assumption, not a forecast."], ["post_return_pct", "Return after retirement (%)"],
    ["current_corpus", "Savings already set aside (INR)"], ["monthly_sip", "Monthly SIP now (INR)"], ["step_up_pct", "Yearly SIP step-up (%)"],
  ];
  const chart = res ? [{ name: "Corpus", needed: res.corpus_needed, projected: res.projected_corpus }] : [];
  return (
    <div className="space-y-6">
      <form onSubmit={run} className="card grid gap-3 sm:grid-cols-3 lg:grid-cols-5" aria-label="Retirement inputs">
        {fields.map(([k, label, hint]) => (
          <Field key={k} label={label} htmlFor={`r-${k}`} hint={hint}><input id={`r-${k}`} className="input" inputMode="decimal" value={(f as Json)[k]} onChange={set(k)} /></Field>
        ))}
        <div className="sm:col-span-3 lg:col-span-5"><button className="btn-primary">Check my retirement plan</button></div>
      </form>
      <ErrorNote error={error} />
      {res && (
        <>
          <section className="grid gap-3 sm:grid-cols-4" aria-label="Retirement result">
            <Stat label={`Monthly expenses at ${f.retirement_age} (inflated)`} value={inr(res.monthly_expense_at_retirement)} />
            <Stat label="Corpus needed" value={inr(res.corpus_needed)} />
            <Stat label="Corpus you are on track for" value={inr(res.projected_corpus)} />
            <Stat label={res.on_track ? "Status" : "Shortfall"} value={res.on_track ? "▲ On track" : `▼ ${inr(res.gap)}`} tone={res.on_track ? "ok" : "warn"} />
          </section>
          <section className="card space-y-2 text-sm" aria-label="What to change">
            {res.on_track
              ? <p><span aria-hidden>✓ </span>With these assumptions your projected corpus covers the corpus needed.</p>
              : <p><span aria-hidden>! </span>To close the gap you would need roughly <strong>{inr(res.extra_monthly_sip_needed)}</strong> more per month (a flat extra SIP, no step-up) for the next {res.years_to_retirement} years.</p>}
            <p className="text-muted">{Number(res.of_which_existing_corpus) > 0 ? <>Of the projected corpus, {inr(res.of_which_existing_corpus)} comes from savings you already have and {inr(res.of_which_sip)} from your SIP.</> : <>The projected corpus of {inr(res.of_which_sip)} comes entirely from your SIP.</>}</p>
          </section>
          <div className="card" aria-label="Corpus needed versus projected">
            <h2 className="h2">Needed vs projected</h2>
            <div className="h-56" role="img" aria-label="Bar chart comparing the corpus needed with the projected corpus">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={chart}>
                  <CartesianGrid strokeDasharray="3 3" stroke="rgb(var(--line))" />
                  <XAxis dataKey="name" stroke="rgb(var(--muted))" /><YAxis stroke="rgb(var(--muted))" width={56} tickFormatter={compact} />
                  <Tooltip cursor={{ fill: "rgba(148,163,184,0.12)" }} contentStyle={tip} formatter={(v) => inr(v)} /><Legend />
                  <Bar dataKey="needed" name="Needed" fill={WARN} /><Bar dataKey="projected" name="Projected" fill={BRAND} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>
          <Notes r={res} />
        </>
      )}
    </div>
  );
}

/* ------------------------------------------------------------ Portfolio */
function PortfolioTab() {
  const [rows, setRows] = useState([
    { name: "Nifty index fund", asset_class: "Equity", value: "400000" },
    { name: "Corporate bond fund", asset_class: "Debt", value: "250000" },
    { name: "Gold ETF", asset_class: "Gold", value: "100000" },
  ]);
  const [target, setTarget] = useState<Record<string, string>>({});
  const [res, setRes] = useState<Json>(null);
  const [error, setError] = useState<unknown>(null);
  async function run(e: FormEvent) {
    e.preventDefault(); setError(null);
    const t = Object.fromEntries(Object.entries(target).filter(([, v]) => v.trim() !== "").map(([k, v]) => [k, num(v)]));
    try {
      setRes(await api("/planning/portfolio", { body: { holdings: rows.map((r) => ({ name: r.name || null, asset_class: r.asset_class, value: num(r.value) })), target: Object.keys(t).length ? t : null } }));
    } catch (err) { setError(err); setRes(null); }
  }
  const upd = (i: number, k: string, v: string) => setRows(rows.map((r, j) => (j === i ? { ...r, [k]: v } : r)));
  return (
    <div className="space-y-6">
      <form onSubmit={run} className="card space-y-3" aria-label="Portfolio inputs">
        <h2 className="h2">Your holdings</h2>
        {rows.map((r, i) => (
          <div key={i} className="grid gap-2 sm:grid-cols-[2fr_1fr_1fr_auto] sm:items-end">
            <Field label="Name" htmlFor={`p-n${i}`}><input id={`p-n${i}`} className="input" maxLength={60} value={r.name} onChange={(e) => upd(i, "name", e.target.value)} /></Field>
            <Field label="Asset class" htmlFor={`p-c${i}`}>
              <select id={`p-c${i}`} className="input" value={r.asset_class} onChange={(e) => upd(i, "asset_class", e.target.value)}>{CLASSES.map((c) => <option key={c}>{c}</option>)}</select>
            </Field>
            <Field label="Current value (INR)" htmlFor={`p-v${i}`}><input id={`p-v${i}`} className="input" inputMode="decimal" required value={r.value} onChange={(e) => upd(i, "value", e.target.value)} /></Field>
            <button type="button" className="btn-ghost" aria-label={`Remove holding ${i + 1}`} disabled={rows.length < 2} onClick={() => setRows(rows.filter((_, j) => j !== i))}>Remove</button>
          </div>
        ))}
        {rows.length < 30 && <button type="button" className="btn-ghost" onClick={() => setRows([...rows, { name: "", asset_class: "Equity", value: "" }])}>Add holding</button>}
        <details>
          <summary className="cursor-pointer text-sm">Optional: compare with a target mix (must add up to 100)</summary>
          <div className="mt-2 grid gap-2 sm:grid-cols-5">
            {CLASSES.map((c) => (
              <Field key={c} label={`${c} %`} htmlFor={`t-${c}`}><input id={`t-${c}`} className="input" inputMode="decimal" value={target[c] ?? ""} onChange={(e) => setTarget({ ...target, [c]: e.target.value })} /></Field>
            ))}
          </div>
        </details>
        <button className="btn-primary">Analyse my portfolio</button>
      </form>
      <ErrorNote error={error} />
      {res && (
        <>
          <section className="grid gap-3 sm:grid-cols-3" aria-label="Portfolio result">
            <Stat label="Total value" value={inr(res.total_value)} />
            <Stat label="Concentration score (HHI, 10,000 = one holding)" value={String(Math.round(res.concentration_hhi))} />
            <Stat label="Flags" value={res.flags.length ? `${res.flags.length} to review` : "None"} tone={res.flags.length ? "warn" : "ok"} />
          </section>
          {res.flags.length > 0 && (
            <ul className="space-y-2" aria-label="Warnings">
              {res.flags.map((fl: Json) => <li key={fl.code} className="rounded-lg border border-warn/50 bg-warn/10 p-3 text-sm"><span aria-hidden>! </span>{fl.text}</li>)}
            </ul>
          )}
          <div className="card overflow-x-auto" aria-label="Allocation by asset class">
            <h2 className="h2">Allocation</h2>
            <table className="w-full text-sm">
              <caption className="sr-only">Allocation by asset class{res.drift ? " compared with the target" : ""}</caption>
              <thead><tr className="text-left"><th>Asset class</th><th>Value</th><th>Share</th>{res.drift && <><th>Target</th><th>Difference</th></>}</tr></thead>
              <tbody>
                {(res.drift ?? res.allocation.map((a: Json) => ({ asset_class: a.asset_class, current_pct: a.pct }))).map((d: Json) => {
                  const a = res.allocation.find((x: Json) => x.asset_class === d.asset_class);
                  return (
                    <tr key={d.asset_class} className="border-t border-line">
                      <td className="py-2">{d.asset_class}</td><td>{inr(a?.value ?? 0)}</td><td>{d.current_pct}%</td>
                      {res.drift && <><td>{d.target_pct}%</td><td>{d.difference_pct > 0 ? "▲ +" : d.difference_pct < 0 ? "▼ " : ""}{d.difference_pct}%</td></>}
                    </tr>);
                })}
              </tbody>
            </table>
          </div>
          <div className="card overflow-x-auto" aria-label="Holdings">
            <h2 className="h2">Holdings, largest first</h2>
            <table className="w-full text-sm">
              <caption className="sr-only">Holdings sorted by value</caption>
              <thead><tr className="text-left"><th>Name</th><th>Class</th><th>Value</th><th>Share</th></tr></thead>
              <tbody>{res.holdings.map((h: Json, i: number) => <tr key={i} className="border-t border-line"><td className="py-2">{h.name}</td><td>{h.asset_class}</td><td>{inr(h.value)}</td><td>{h.pct}%</td></tr>)}</tbody>
            </table>
          </div>
          <p className="text-xs text-muted">{res.disclaimer}</p>
        </>
      )}
    </div>
  );
}

export default function PlanningPage() {
  const [tab, setTab] = useState<Tab>("sip");
  return (
    <div className="space-y-6">
      <h1 className="h1">Planning calculators</h1>
      <p className="text-sm text-muted">Projections from the assumptions you enter, calculated by code (no AI involved). Educational only, not licensed investment advice and not SEBI-registered advice.</p>
      <div role="tablist" aria-label="Calculators" className="flex gap-2">
        {TABS.map(([k, label]) => (
          <button key={k} role="tab" id={`tab-${k}`} aria-selected={tab === k} aria-controls={`panel-${k}`} className={tab === k ? "btn-primary" : "btn-ghost"} onClick={() => setTab(k)}>{label}</button>
        ))}
      </div>
      <div role="tabpanel" id={`panel-${tab}`} aria-labelledby={`tab-${tab}`}>
        {tab === "sip" ? <SipTab /> : tab === "retire" ? <RetireTab /> : <PortfolioTab />}
      </div>
    </div>
  );
}
