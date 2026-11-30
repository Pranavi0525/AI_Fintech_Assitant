"use client";
import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { api, apiData, Json } from "@/lib/api";
import { inr, newIdempotencyKey } from "@/lib/format";
import { useRequireLogin } from "@/lib/session";
import { DecisionBadge, Empty, ErrorNote, Field, Loading, StatusBadge } from "@/components/ui";

function Reasons({ reasons }: { reasons?: Json[] }) {
  if (!reasons?.length) return null;
  return (
    <ul className="list-disc space-y-1 pl-5 text-sm">
      {reasons.map((r, i) => (
        <li key={i}>{r.feature}: {r.effect ?? ""}{typeof r.shap_value === "number" ? ` (impact ${r.shap_value.toFixed(3)})` : ""}</li>
      ))}
    </ul>
  );
}

export default function PayPage() {
  const { token, ready, onError } = useRequireLogin();
  const [bens, setBens] = useState<Json[] | null>(null);
  const [bills, setBills] = useState<Json[] | null>(null);
  const [error, setError] = useState<unknown>(null);

  // transfer form
  const [benId, setBenId] = useState("");
  const [amount, setAmount] = useState("");
  const [pre, setPre] = useState<Json>(null);
  const [result, setResult] = useState<Json>(null);
  const [busy, setBusy] = useState<string>("");
  const key = useRef(newIdempotencyKey());

  // beneficiary + bill forms
  const [bName, setBName] = useState("");
  const [bAcct, setBAcct] = useState("");
  const [biller, setBiller] = useState("");
  const [billAmt, setBillAmt] = useState("");
  const [billDue, setBillDue] = useState("");
  const [billRec, setBillRec] = useState(false);
  const [billResult, setBillResult] = useState<Record<number, Json>>({});
  const billKeys = useRef<Record<number, string>>({});

  const loadAll = useCallback(async () => {
    if (!token) return;
    try {
      setBens(await apiData("/beneficiaries", { token }));
      setBills(await apiData("/bills", { token }));
    } catch (e) { if (!onError(e)) setError(e); }
  }, [token]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { void loadAll(); }, [loadAll]);

  function resetAttempt() { setPre(null); setResult(null); key.current = newIdempotencyKey(); }

  async function check(e: FormEvent) {
    e.preventDefault();
    setError(null); setResult(null); setBusy("check");
    try { setPre(await apiData("/precheck", { token, body: { beneficiary_id: Number(benId), amount: amount.trim() } })); }
    catch (err) { if (!onError(err)) setError(err); }
    finally { setBusy(""); }
  }

  async function pay() {
    setError(null); setBusy("pay");
    try {
      const r = await apiData("/transfer", { token, body: { beneficiary_id: Number(benId), amount: amount.trim() }, headers: { "Idempotency-Key": key.current } });
      setResult(r); void loadAll();
    } catch (err) { if (!onError(err)) setError(err); }
    finally { setBusy(""); }
  }

  async function addBen(e: FormEvent) {
    e.preventDefault(); setError(null); setBusy("ben");
    try { await apiData("/beneficiaries", { token, body: { name: bName.trim(), account_number: bAcct.trim() } }); setBName(""); setBAcct(""); await loadAll(); }
    catch (err) { if (!onError(err)) setError(err); }
    finally { setBusy(""); }
  }

  async function addBill(e: FormEvent) {
    e.preventDefault(); setError(null); setBusy("bill");
    try {
      await apiData("/bills", { token, body: { biller: biller.trim(), amount: billAmt.trim(), due_date: billDue, recurring: billRec } });
      setBiller(""); setBillAmt(""); setBillDue(""); setBillRec(false); await loadAll();
    } catch (err) { if (!onError(err)) setError(err); }
    finally { setBusy(""); }
  }

  async function payBill(id: number) {
    setError(null); setBusy(`b${id}`);
    billKeys.current[id] ??= newIdempotencyKey();
    try {
      const r = await apiData("/bill", { token, body: { bill_id: id }, headers: { "Idempotency-Key": billKeys.current[id] } });
      setBillResult((m) => ({ ...m, [id]: r })); await loadAll();
    } catch (err) { if (!onError(err)) setError(err); }
    finally { setBusy(""); }
  }

  if (!ready || !token) return <Loading />;
  const chosen = bens?.find((b) => String(b.id) === benId);

  return (
    <div className="space-y-6">
      <h1 className="h1">Pay (SIMULATED)</h1>
      <ErrorNote error={error} />

      <section className="card space-y-4" aria-label="Transfer money">
        <h2 className="h2">Send money</h2>
        {!bens ? <Loading /> : bens.length === 0 ? <Empty>Add a beneficiary first.</Empty> : (
          <form onSubmit={check} className="grid gap-3 sm:grid-cols-[1fr_1fr_auto] sm:items-end">
            <Field label="Beneficiary" htmlFor="ben">
              <select id="ben" className="input" required value={benId} onChange={(e) => { setBenId(e.target.value); resetAttempt(); }}>
                <option value="">Select…</option>
                {bens.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
              </select>
            </Field>
            <Field label="Amount (INR)" htmlFor="amt">
              <input id="amt" className="input" inputMode="decimal" required pattern="^\d+(\.\d{1,2})?$" value={amount}
                onChange={(e) => { setAmount(e.target.value); resetAttempt(); }} placeholder="500.00" />
            </Field>
            <button className="btn-ghost" disabled={busy === "check" || !benId || !amount}>{busy === "check" ? "Checking…" : "Check safety"}</button>
          </form>
        )}

        {pre && (
          <div className="rounded-lg border border-line p-3 text-sm space-y-2" role="status" aria-label="Safety check result">
            <p className="font-semibold">Safety check for {inr(pre.amount)} to {chosen?.name ?? pre.beneficiary?.name}: <DecisionBadge decision={pre.decision} /></p>
            <p>Score {typeof pre.score === "number" ? pre.score.toFixed(4) : "n/a"}. Would be: <StatusBadge status={pre.would_status} />. No money has moved.</p>
            {pre.funds_and_limits_problem && <p className="text-warn">Note: {String(pre.funds_and_limits_problem)}</p>}
            <Reasons reasons={pre.reasons} />
            {pre.decision === "BLOCK" && <p className="text-bad">The payment would be blocked. You can still press Pay to see the real outcome.</p>}
            {pre.decision === "REVIEW" && <p className="text-warn">The payment would be held for admin review.</p>}
            {!result && (
              <button className="btn-primary" onClick={pay} disabled={busy === "pay"}>{busy === "pay" ? "Paying…" : `Confirm and pay ${inr(pre.amount)}`}</button>
            )}
          </div>
        )}
        {result && (
          <div className="rounded-lg border border-line p-3 text-sm space-y-1" role="status" aria-label="Payment result">
            <p className="font-semibold">Payment #{result.id}: <StatusBadge status={result.status} /> <DecisionBadge decision={result.fraud_decision} /></p>
            {result.note && <p className="text-muted">{result.note}</p>}
            {result.idempotent_replay && <p className="text-muted">This was a repeat of an earlier request: nothing was debited twice.</p>}
          </div>
        )}
      </section>

      <section className="grid gap-6 lg:grid-cols-2">
        <div className="card space-y-3" aria-label="Beneficiaries">
          <h2 className="h2">Beneficiaries</h2>
          {bens && bens.length > 0 && (
            <ul className="space-y-1 text-sm">{bens.map((b) => <li key={b.id}>{b.name} <span className="text-muted">{b.account_number_masked ?? b.account_masked ?? b.masked_account ?? ""}</span></li>)}</ul>
          )}
          <form onSubmit={addBen} className="space-y-3" aria-label="Add beneficiary">
            <Field label="Name" htmlFor="bn"><input id="bn" className="input" value={bName} onChange={(e) => setBName(e.target.value)} required maxLength={60} /></Field>
            <Field label="Account number (demo: SIM-style)" htmlFor="ba" hint="6 to 20 characters. Demo values only; never enter a real account number.">
              <input id="ba" className="input" value={bAcct} onChange={(e) => setBAcct(e.target.value)} required minLength={6} maxLength={20} autoComplete="off" />
            </Field>
            <button className="btn-ghost" disabled={busy === "ben"}>Add beneficiary</button>
          </form>
        </div>

        <div className="card space-y-3" aria-label="Bills">
          <h2 className="h2">Bills</h2>
          {!bills ? <Loading /> : bills.length === 0 ? <Empty>No bills yet.</Empty> : (
            <ul className="space-y-2 text-sm">
              {bills.map((b) => (
                <li key={b.id} className="flex flex-wrap items-center justify-between gap-2 border-b border-line pb-2 last:border-0">
                  <span>{b.biller}: {inr(b.amount)}, due {b.due_date} {b.recurring ? "(recurring)" : ""} <StatusBadge status={b.status} /></span>
                  {b.status === "PENDING" && <button className="btn-primary" onClick={() => payBill(b.id)} disabled={busy === `b${b.id}`}>Pay bill</button>}
                  {billResult[b.id] && <span className="w-full text-muted">Result: {billResult[b.id].status}, fraud check {billResult[b.id].fraud_decision}</span>}
                </li>
              ))}
            </ul>
          )}
          <form onSubmit={addBill} className="space-y-3" aria-label="Add bill">
            <Field label="Biller" htmlFor="bl"><input id="bl" className="input" value={biller} onChange={(e) => setBiller(e.target.value)} required maxLength={60} /></Field>
            <div className="grid grid-cols-2 gap-3">
              <Field label="Amount (INR)" htmlFor="bm"><input id="bm" className="input" inputMode="decimal" value={billAmt} onChange={(e) => setBillAmt(e.target.value)} required pattern="^\d+(\.\d{1,2})?$" /></Field>
              <Field label="Due date" htmlFor="bd"><input id="bd" type="date" className="input" value={billDue} onChange={(e) => setBillDue(e.target.value)} required /></Field>
            </div>
            <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={billRec} onChange={(e) => setBillRec(e.target.checked)} /> Recurring monthly</label>
            <button className="btn-ghost" disabled={busy === "bill"}>Add bill</button>
          </form>
        </div>
      </section>
    </div>
  );
}
