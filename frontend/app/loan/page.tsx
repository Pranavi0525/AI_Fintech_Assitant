"use client";
import { FormEvent, useState } from "react";
import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api, Json } from "@/lib/api";
import { inr } from "@/lib/format";
import { ErrorNote, Field } from "@/components/ui";

const TYPES = ["personal", "home", "car", "education"];
const MAX_YEARS: Record<string, number> = { personal: 7, home: 30, car: 8, education: 15 };
const PRIN = "rgb(var(--brand))";
const INT = "rgb(var(--warn))";
const compact = (v: number) => (v >= 1e7 ? `${(v / 1e7).toFixed(1)}Cr` : v >= 1e5 ? `${(v / 1e5).toFixed(1)}L` : v >= 1e3 ? `${Math.round(v / 1e3)}k` : String(v));
const tip = { background: "rgb(var(--surface))", border: "1px solid rgb(var(--line))", color: "rgb(var(--ink))" };

function Stat({ label, value }: { label: string; value: string }) {
  return <div className="card"><p className="text-xs text-muted">{label}</p><p className="text-lg font-bold">{value}</p></div>;
}

export default function LoanPage() {
  const [f, setF] = useState({ loan_type: "home", principal: "1000000", annual_rate_pct: "9", years: "5", extra_monthly: "0", lump_sum: "0", lump_sum_month: "12" });
  const [res, setRes] = useState<Json>(null);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [monthly, setMonthly] = useState(false);
  const [page, setPage] = useState(0);

  const [offers, setOffers] = useState([
    { name: "Bank A", principal: "1000000", annual_rate_pct: "9", years: "5" },
    { name: "Bank B", principal: "1000000", annual_rate_pct: "8.5", years: "7" },
  ]);
  const [cmp, setCmp] = useState<Json>(null);
  const [cmpErr, setCmpErr] = useState<unknown>(null);

  async function calc(e: FormEvent) {
    e.preventDefault(); setError(null); setBusy(true); setPage(0);
    try {
      setRes(await api("/loan/calc", { body: {
        loan_type: f.loan_type, principal: Number(f.principal), annual_rate_pct: Number(f.annual_rate_pct), years: Number(f.years),
        extra_monthly: Number(f.extra_monthly || 0), lump_sum: Number(f.lump_sum || 0), lump_sum_month: Number(f.lump_sum_month || 1),
      } }));
    } catch (err) { setError(err); setRes(null); } finally { setBusy(false); }
  }

  async function compare(e: FormEvent) {
    e.preventDefault(); setCmpErr(null);
    try {
      setCmp(await api("/loan/compare", { body: { offers: offers.map((o) => ({
        name: o.name, loan_type: f.loan_type, principal: Number(o.principal), annual_rate_pct: Number(o.annual_rate_pct), months: Math.round(Number(o.years) * 12) })) } }));
    } catch (err) { setCmpErr(err); setCmp(null); }
  }

  const s = res?.summary;
  const pp = res?.prepayment;
  const rows: Json[] = monthly ? res?.schedule ?? [] : res?.yearly ?? [];
  const PAGE = 12;
  const shown = monthly ? rows.slice(page * PAGE, page * PAGE + PAGE) : rows;
  const interestShare = s ? Math.round((s.total_interest / s.total_payment) * 100) : 0;

  return (
    <div className="space-y-6">
      <h1 className="h1">Loan and EMI calculator</h1>
      <p className="text-sm text-muted">{res?.disclaimer ?? "Illustrative calculation for education only. Real loans may differ because of lender rounding, fees, insurance and floating rates."}</p>

      <form onSubmit={calc} className="card grid gap-3 sm:grid-cols-3" aria-label="Loan inputs">
        <Field label="Loan type" htmlFor="lt">
          <select id="lt" className="input" value={f.loan_type} onChange={(e) => setF({ ...f, loan_type: e.target.value })}>
            {TYPES.map((t) => <option key={t} value={t}>{t[0].toUpperCase() + t.slice(1)}</option>)}
          </select>
        </Field>
        <Field label="Loan amount (INR)" htmlFor="lp"><input id="lp" className="input" inputMode="decimal" required value={f.principal} onChange={(e) => setF({ ...f, principal: e.target.value })} /></Field>
        <Field label="Interest rate (% per year)" htmlFor="lr"><input id="lr" className="input" inputMode="decimal" required value={f.annual_rate_pct} onChange={(e) => setF({ ...f, annual_rate_pct: e.target.value })} /></Field>
        <Field label={`Tenure (years, max ${MAX_YEARS[f.loan_type]})`} htmlFor="ly"><input id="ly" className="input" inputMode="decimal" required value={f.years} onChange={(e) => setF({ ...f, years: e.target.value })} /></Field>
        <Field label="Extra payment every month (optional)" htmlFor="le"><input id="le" className="input" inputMode="decimal" value={f.extra_monthly} onChange={(e) => setF({ ...f, extra_monthly: e.target.value })} /></Field>
        <div className="grid grid-cols-2 gap-2">
          <Field label="One-time prepayment" htmlFor="ll"><input id="ll" className="input" inputMode="decimal" value={f.lump_sum} onChange={(e) => setF({ ...f, lump_sum: e.target.value })} /></Field>
          <Field label="In month no." htmlFor="lm"><input id="lm" className="input" inputMode="numeric" value={f.lump_sum_month} onChange={(e) => setF({ ...f, lump_sum_month: e.target.value })} /></Field>
        </div>
        <div className="sm:col-span-3"><button className="btn-primary" disabled={busy}>{busy ? "Calculating…" : "Calculate"}</button></div>
      </form>
      <ErrorNote error={error} />

      {s && (
        <>
          <section className="grid gap-3 sm:grid-cols-4" aria-label="Loan summary">
            <Stat label="Monthly EMI" value={inr(s.emi)} />
            <Stat label="Total interest" value={inr(s.total_interest)} />
            <Stat label="Total repayment" value={inr(s.total_payment)} />
            <Stat label="Interest share of repayment" value={`${interestShare}%`} />
          </section>

          {pp && (
            <section className="card text-sm space-y-1" aria-label="Prepayment impact">
              <h2 className="h2">With your extra payments</h2>
              <p>Loan ends in <strong>{pp.months}</strong> months instead of {s.months} (<strong>{pp.months_saved} months sooner</strong>).</p>
              <p>Interest paid {inr(pp.total_interest)}: you save <strong>{inr(pp.interest_saved)}</strong>.</p>
            </section>
          )}

          <section className="grid gap-6 lg:grid-cols-2">
            <div className="card" aria-label="Principal versus interest by year">
              <h2 className="h2">Principal vs interest, by year</h2>
              <div className="h-64" role="img" aria-label="Stacked bars of principal and interest paid each year">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={res.yearly}>
                    <CartesianGrid strokeDasharray="3 3" stroke="rgb(var(--line))" />
                    <XAxis dataKey="year" stroke="rgb(var(--muted))" /><YAxis stroke="rgb(var(--muted))" width={56} tickFormatter={compact} />
                    <Tooltip contentStyle={tip} formatter={(v) => inr(v)} /><Legend />
                    <Bar dataKey="principal" name="Principal" stackId="a" fill={PRIN} />
                    <Bar dataKey="interest" name="Interest" stackId="a" fill={INT} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </div>
            <div className="card" aria-label="Outstanding balance">
              <h2 className="h2">Outstanding balance</h2>
              <div className="h-64" role="img" aria-label="Line chart of the balance at the end of each year">
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart data={[{ year: 0, closing_balance: s.principal }, ...res.yearly]}>
                    <CartesianGrid strokeDasharray="3 3" stroke="rgb(var(--line))" />
                    <XAxis dataKey="year" stroke="rgb(var(--muted))" /><YAxis stroke="rgb(var(--muted))" width={56} tickFormatter={compact} />
                    <Tooltip contentStyle={tip} formatter={(v) => inr(v)} />
                    <Line dataKey="closing_balance" name="Balance" stroke={PRIN} strokeWidth={2} dot />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            </div>
          </section>

          <section className="card space-y-3" aria-label="Amortisation table">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="h2">Amortisation schedule</h2>
              <button className="btn-ghost" onClick={() => { setMonthly(!monthly); setPage(0); }}>{monthly ? "Show by year" : "Show every month"}</button>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <caption className="sr-only">{monthly ? "Monthly" : "Yearly"} amortisation schedule</caption>
                <thead><tr className="text-left"><th>{monthly ? "Month" : "Year"}</th>{monthly && <th>EMI</th>}<th>Principal</th><th>Interest</th><th>Balance</th></tr></thead>
                <tbody>
                  {shown.map((r, i) => (
                    <tr key={i} className="border-t border-line">
                      <td>{monthly ? r.month : r.year}</td>{monthly && <td>{inr(r.emi_paid)}</td>}
                      <td>{inr(r.principal)}</td><td>{inr(r.interest)}</td><td>{inr(monthly ? r.balance : r.closing_balance)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {monthly && (
              <div className="flex items-center gap-2 text-sm">
                <button className="btn-ghost" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</button>
                <span>Page {page + 1} of {Math.max(1, Math.ceil(rows.length / PAGE))}</span>
                <button className="btn-ghost" disabled={(page + 1) * PAGE >= rows.length} onClick={() => setPage(page + 1)}>Next</button>
              </div>
            )}
          </section>
        </>
      )}

      <section className="card space-y-3" aria-label="Compare loan offers">
        <h2 className="h2">Compare loan offers</h2>
        <form onSubmit={compare} className="space-y-3">
          {offers.map((o, i) => (
            <div key={i} className="grid gap-2 sm:grid-cols-4">
              <Field label={`Offer ${i + 1} name`} htmlFor={`on${i}`}><input id={`on${i}`} className="input" value={o.name} onChange={(e) => setOffers(offers.map((x, j) => j === i ? { ...x, name: e.target.value } : x))} /></Field>
              <Field label="Amount" htmlFor={`op${i}`}><input id={`op${i}`} className="input" inputMode="decimal" value={o.principal} onChange={(e) => setOffers(offers.map((x, j) => j === i ? { ...x, principal: e.target.value } : x))} /></Field>
              <Field label="Rate %" htmlFor={`or${i}`}><input id={`or${i}`} className="input" inputMode="decimal" value={o.annual_rate_pct} onChange={(e) => setOffers(offers.map((x, j) => j === i ? { ...x, annual_rate_pct: e.target.value } : x))} /></Field>
              <Field label="Years" htmlFor={`oy${i}`}><input id={`oy${i}`} className="input" inputMode="decimal" value={o.years} onChange={(e) => setOffers(offers.map((x, j) => j === i ? { ...x, years: e.target.value } : x))} /></Field>
            </div>
          ))}
          <div className="flex gap-2">
            <button className="btn-primary">Compare</button>
            {offers.length < 4 && <button type="button" className="btn-ghost" onClick={() => setOffers([...offers, { name: `Bank ${String.fromCharCode(65 + offers.length)}`, principal: offers[0].principal, annual_rate_pct: "9", years: "5" }])}>Add offer</button>}
          </div>
        </form>
        <ErrorNote error={cmpErr} />
        {cmp && (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <caption className="sr-only">Loan offer comparison</caption>
              <thead><tr className="text-left"><th>Offer</th><th>EMI</th><th>Total interest</th><th>Total payment</th><th></th></tr></thead>
              <tbody>
                {cmp.offers.map((o: Json, i: number) => (
                  <tr key={i} className="border-t border-line">
                    <td>{o.name}</td><td>{inr(o.emi)}</td><td>{inr(o.total_interest)}</td><td>{inr(o.total_payment)}</td>
                    <td>{o.name === cmp.cheapest_total_cost ? "✔ Lowest total cost" : ""}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="pt-2 text-xs text-muted">{cmp.note}</p>
          </div>
        )}
      </section>
    </div>
  );
}
