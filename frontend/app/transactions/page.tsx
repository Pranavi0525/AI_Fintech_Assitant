"use client";
import { useCallback, useEffect, useState } from "react";
import { apiData, Json } from "@/lib/api";
import { inr, shortDate } from "@/lib/format";
import { useRequireLogin } from "@/lib/session";
import { DecisionBadge, Empty, ErrorNote, Loading, StatusBadge } from "@/components/ui";

const PAGE = 15;

export default function Transactions() {
  const { token, ready, onError } = useRequireLogin();
  const [items, setItems] = useState<Json[] | null>(null);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [status, setStatus] = useState("");
  const [type, setType] = useState("");
  const [error, setError] = useState<unknown>(null);

  const load = useCallback(async () => {
    if (!token) return;
    setError(null);
    const q = new URLSearchParams({ limit: String(PAGE), offset: String(offset) });
    if (status) q.set("status", status);
    if (type) q.set("type", type);
    try {
      const d = await apiData(`/transactions?${q}`, { token });
      setItems(d?.items ?? []); setTotal(d?.total ?? 0);
    } catch (e) { if (!onError(e)) setError(e); }
  }, [token, offset, status, type]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { void load(); }, [load]);

  if (!ready || !token) return <Loading />;
  return (
    <div className="space-y-4">
      <h1 className="h1">Transactions</h1>
      <form className="flex flex-wrap items-end gap-3" aria-label="Filters" onSubmit={(e) => e.preventDefault()}>
        <div><label htmlFor="st" className="label">Status</label>
          <select id="st" className="input" value={status} onChange={(e) => { setOffset(0); setStatus(e.target.value); }}>
            <option value="">All</option>{["COMPLETED", "BLOCKED", "PENDING_REVIEW", "FAILED", "REVERSED"].map((s) => <option key={s} value={s}>{s}</option>)}
          </select></div>
        <div><label htmlFor="ty" className="label">Type</label>
          <select id="ty" className="input" value={type} onChange={(e) => { setOffset(0); setType(e.target.value); }}>
            <option value="">All</option><option value="TRANSFER">TRANSFER</option><option value="BILL_PAYMENT">BILL_PAYMENT</option>
          </select></div>
        <button type="button" className="btn-ghost" onClick={() => void load()}>Refresh</button>
      </form>
      <ErrorNote error={error} />
      {!items ? <Loading /> : items.length === 0 ? <Empty>No transactions match.</Empty> : (
        <div className="card overflow-x-auto p-0">
          <table className="w-full min-w-[720px] text-left text-sm">
            <caption className="sr-only">Your transactions (simulated)</caption>
            <thead className="border-b border-line text-muted"><tr>
              <th className="p-3">#</th><th className="p-3">Date</th><th className="p-3">Type</th><th className="p-3">To</th>
              <th className="p-3 text-right">Amount</th><th className="p-3">Status</th><th className="p-3">Fraud check</th><th className="p-3">Category</th>
            </tr></thead>
            <tbody>
              {items.map((t) => (
                <tr key={t.id} className="border-b border-line last:border-0">
                  <td className="p-3">{t.id}</td><td className="p-3">{shortDate(t.created_at)}</td><td className="p-3">{t.type}</td><td className="p-3">{t.to}</td>
                  <td className="p-3 text-right">{inr(t.amount)}</td><td className="p-3"><StatusBadge status={t.status} /></td>
                  <td className="p-3"><DecisionBadge decision={t.fraud_decision} />{typeof t.fraud_score === "number" ? <span className="ml-1 text-xs text-muted">{t.fraud_score.toFixed(3)}</span> : null}</td>
                  <td className="p-3">{t.category ?? ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="flex items-center gap-3 text-sm">
        <button className="btn-ghost" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>Previous</button>
        <span className="text-muted">{total === 0 ? "0" : `${offset + 1}-${Math.min(offset + PAGE, total)}`} of {total}</span>
        <button className="btn-ghost" disabled={offset + PAGE >= total} onClick={() => setOffset(offset + PAGE)}>Next</button>
      </div>
    </div>
  );
}
