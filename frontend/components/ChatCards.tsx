"use client";
import Link from "next/link";
import { useRef, useState } from "react";
import { api, ApiError, ChatCard, Json } from "@/lib/api";
import { inr, newIdempotencyKey, pct } from "@/lib/format";
import { DecisionBadge, ErrorNote, Severity, StatusBadge } from "./ui";

function Bars({ rows }: { rows: { label: string; value: number; note?: string }[] }) {
  const max = Math.max(1, ...rows.map((r) => r.value));
  return (
    <ul className="space-y-1.5">
      {rows.map((r) => (
        <li key={r.label} className="text-sm">
          <div className="flex justify-between gap-2"><span>{r.label}</span><span className="text-muted">{r.note}</span></div>
          <div className="h-2 rounded bg-line" aria-hidden><div className="h-2 rounded bg-brand" style={{ width: `${(r.value / max) * 100}%` }} /></div>
        </li>
      ))}
    </ul>
  );
}

function ReasonList({ reasons }: { reasons: Json[] }) {
  if (!reasons?.length) return null;
  return (
    <ul className="list-disc space-y-1 pl-5 text-sm">
      {reasons.map((r, i) => <li key={i}>{r.plain ?? `${r.feature}: ${r.effect ?? ""}`}</li>)}
    </ul>
  );
}

/** The ONLY place money moves from the chat page: an explicit Confirm click, with a stable Idempotency-Key. */
function ConfirmPayment({ data, token }: { data: Json; token: string | null }) {
  const key = useRef(newIdempotencyKey());
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<Json>(null);
  const [error, setError] = useState<unknown>(null);

  async function confirm() {
    if (!token) { setError(new ApiError("Please log in again.", 401)); return; }
    setBusy(true); setError(null);
    try {
      const res = data.action === "pay_bill"
        ? await api("/bill", { token, body: { bill_id: data.bill_id }, headers: { "Idempotency-Key": key.current } })
        : await api("/transfer", { token, body: { beneficiary_id: data.beneficiary_id, amount: data.amount }, headers: { "Idempotency-Key": key.current } });
      setDone(res?.data ?? res);
    } catch (e) { setError(e); }
    finally { setBusy(false); }
  }

  return (
    <div className="rounded-lg border border-warn/60 bg-warn/10 p-3 text-sm" role="group" aria-label="Confirm payment">
      <p className="font-semibold">{data.action === "pay_bill" ? "Pay bill" : "Transfer"} (SIMULATED)</p>
      <p>To <strong>{data.payee}</strong>: <strong>{inr(data.amount)}</strong>{data.due_date ? `, due ${data.due_date}` : ""}</p>
      {!done && (
        <div className="mt-2 flex gap-2">
          <button className="btn-primary" onClick={confirm} disabled={busy}>{busy ? "Paying…" : "Confirm payment"}</button>
        </div>
      )}
      <div className="mt-2"><ErrorNote error={error} /></div>
      {done && (
        <div className="mt-2 space-y-1" role="status">
          <p>Result: <StatusBadge status={done.status} /> <DecisionBadge decision={done.fraud_decision} />
            {done.idempotent_replay ? " (repeat request: no second debit)" : ""}</p>
          {done.note && <p className="text-muted">{done.note}</p>}
          <p className="text-muted">Fraud score: {done.fraud_score ?? "n/a"}</p>
        </div>
      )}
    </div>
  );
}

export function CardView({ card, token }: { card: ChatCard; token: string | null }) {
  const d = card.data ?? {};
  switch (card.type) {
    case "confirm_payment":
      return <ConfirmPayment data={d} token={token} />;

    case "fraud_result":
      return (
        <div className="rounded-lg border border-line p-3 text-sm space-y-2" role="group" aria-label="Safety check result">
          <p className="font-semibold">Safety check: {inr(d.amount)} to {d.payee} <DecisionBadge decision={d.decision} /></p>
          <p>Score <strong>{typeof d.score === "number" ? d.score.toFixed(4) : "n/a"}</strong>. This was a check only: no money moved. Would be: <StatusBadge status={d.would_status} /></p>
          {d.problem && <p className="text-warn">Also note: {String(d.problem)}</p>}
          <ReasonList reasons={d.reasons} />
        </div>
      );

    case "budget_summary": {
      const s = d.summary ?? {};
      const cats: Json[] = (s.spend_by_category ?? []).slice(0, 6);
      return (
        <div className="rounded-lg border border-line p-3 text-sm space-y-3" role="group" aria-label="Budget summary">
          <p className="font-semibold">Spending in {d.month}: {inr(s.total_spend)}</p>
          <Bars rows={cats.map((c) => ({ label: c.category, value: c.amount, note: `${inr(c.amount)} (${pct(c.share_pct, 0)})` }))} />
          {(d.alerts ?? []).length > 0 && (
            <ul className="space-y-1">{d.alerts.slice(0, 5).map((a: Json, i: number) => <li key={i}><Severity level={a.severity} /> {a.message}</li>)}</ul>
          )}
          {(d.tips ?? []).length > 0 && <ul className="list-disc pl-5">{d.tips.slice(0, 4).map((t: string, i: number) => <li key={i}>{t}</li>)}</ul>}
          <p className="text-xs text-muted">{d.meta?.completed_payments_found} completed payments analysed. <Link className="underline" href="/dashboard">Open dashboard</Link></p>
        </div>
      );
    }

    case "allocation":
      return (
        <div className="rounded-lg border border-line p-3 text-sm space-y-3" role="group" aria-label="Educational allocation">
          <p className="font-semibold">Educational allocation for: {d.band}</p>
          <Bars rows={(d.allocation ?? []).map((a: Json) => ({ label: a.asset_class, value: a.applied_pct, note: `${a.applied_pct}%` }))} />
          <ul className="space-y-1">
            {(d.funds ?? []).slice(0, 5).map((f: Json, i: number) => (
              <li key={i}>{f.scheme_name} <span className="text-muted">({f.weight_pct}%{typeof f.cagr_3y === "number" ? `, 3y CAGR ${(f.cagr_3y * 100).toFixed(1)}%` : ""})</span></li>
            ))}
          </ul>
          <p className="text-xs text-muted">Data as of {d.data_as_of}. <Link className="underline" href="/invest">Open Invest page</Link></p>
        </div>
      );

    case "risk_questionnaire":
      return <p className="text-sm"><Link className="btn-primary" href={d.href ?? "/invest"}>Take the risk questionnaire</Link></p>;

    case "add_beneficiary":
      return <p className="text-sm"><Link className="btn-ghost" href={d.href ?? "/pay"}>Add {d.payee ? `"${d.payee}"` : "a payee"} on the Pay page</Link></p>;

    case "reminders":
      return (
        <div className="rounded-lg border border-line p-3 text-sm space-y-1" role="group" aria-label="Bill reminders">
          <p className="font-semibold">Bills (as of {d.as_of})</p>
          {(d.overdue ?? []).map((b: Json) => <p key={`o${b.bill_id}`}><Severity level="high" /> {b.biller}: {inr(b.amount)} overdue since {b.due_date}</p>)}
          {(d.upcoming ?? []).map((b: Json) => <p key={`u${b.bill_id}`}><Severity level="low" /> {b.biller}: {inr(b.amount)} due {b.due_date}</p>)}
          {!(d.overdue ?? []).length && !(d.upcoming ?? []).length && <p className="text-muted">Nothing due.</p>}
        </div>
      );

    case "loan_summary":
      return (
        <div className="rounded-lg border border-line p-3 text-sm space-y-1" role="group" aria-label="Loan summary">
          <p className="font-semibold">{d.loan_type} loan, {d.annual_rate_pct}% for {d.tenure_months} months</p>
          <p>EMI <strong>{inr(d.summary?.emi)}</strong>. Total interest {inr(d.summary?.total_interest)}. Total repayment {inr(d.summary?.total_payment)}.</p>
          <p className="text-xs text-muted">Illustrative only. <Link className="underline" href="/loan">Open the Loan page</Link> for the schedule, charts and prepayment.</p>
        </div>
      );

    case "loan_form":
      return <p className="text-sm"><Link className="btn-primary" href={d.href ?? "/loan"}>Open the Loan calculator</Link></p>;

    case "money_answer": {
      const rows: Json[] = d.rows ?? [];
      const compare = d.query === "compare_months";
      return (
        <div className="rounded-lg border border-line p-3 text-sm space-y-2" role="group" aria-label={d.title ?? "Your money"}>
          <p className="font-semibold">{d.title}</p>
          {rows.length > 0 && (
            <table className="w-full text-left">
              <caption className="sr-only">{d.title}</caption>
              <thead className="text-xs text-muted"><tr>
                <th className="py-1 pr-2">{compare ? "Category" : "Item"}</th>
                {compare ? <><th className="pr-2 text-right">This</th><th className="pr-2 text-right">Before</th><th className="text-right">Change</th></>
                         : <th className="text-right">Amount</th>}
              </tr></thead>
              <tbody>{rows.map((r, i) => (
                <tr key={i} className="border-t border-line">
                  <td className="py-1 pr-2">{r.label}{r.share_pct != null ? <span className="text-muted"> ({r.share_pct}%)</span> : null}{r.count ? <span className="text-muted"> ({r.count}x)</span> : null}</td>
                  {compare ? <><td className="pr-2 text-right">{inr(r.current)}</td><td className="pr-2 text-right">{inr(r.previous)}</td>
                      <td className="text-right">{r.change > 0 ? "▲ " : r.change < 0 ? "▼ " : ""}{inr(Math.abs(r.change))}</td></>
                         : <td className="text-right">{inr(r.amount)}</td>}
                </tr>))}</tbody>
            </table>
          )}
          <p className="text-xs text-muted">
            From {d.data_sources?.entries ?? 0} saved entries (including imported statements) and {d.data_sources?.payments ?? 0} completed simulated payments.{" "}
            <Link className="underline" href="/statements">Import a statement</Link> to include more.
          </p>
        </div>
      );
    }

    case "module_offline":
      return <p role="status" className="rounded-lg border border-bad/50 bg-bad/10 p-3 text-sm"><strong className="text-bad">▲ {d.label} module offline.</strong> {d.reason}. The other modules still work.</p>;

    default:
      return <pre className="overflow-x-auto rounded-lg border border-line p-3 text-xs">{JSON.stringify(d, null, 2)}</pre>;
  }
}

export function Citations({ items }: { items: Json[] }) {
  const [open, setOpen] = useState<number | null>(null);
  if (!items?.length) return null;
  return (
    <div className="mt-2 space-y-1" aria-label="Sources">
      <div className="flex flex-wrap gap-1.5">
        {items.map((c) => (
          <button key={c.n} className="chip hover:bg-bg" aria-expanded={open === c.n} onClick={() => setOpen(open === c.n ? null : c.n)}>
            [{c.n}] {String(c.source ?? "").toUpperCase()} · {c.date ?? "undated"}{c.page ? ` · ${c.page}` : ""}
          </button>
        ))}
      </div>
      {items.filter((c) => c.n === open).map((c) => (
        <blockquote key={c.n} className="rounded-lg border border-line bg-bg p-3 text-sm">
          <p className="font-medium">{c.title}</p>
          <p className="text-xs text-muted">{c.file_name} · {c.date ?? "undated"} · {c.page ?? ""}</p>
          <p className="mt-1">“{c.snippet}”</p>
        </blockquote>
      ))}
    </div>
  );
}
