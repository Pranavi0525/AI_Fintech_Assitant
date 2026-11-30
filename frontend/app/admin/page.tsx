"use client";
import { FormEvent, useCallback, useEffect, useState } from "react";
import { apiData, Json } from "@/lib/api";
import { useRequireLogin } from "@/lib/session";
import { Empty, ErrorNote, Field, Loading } from "@/components/ui";

export default function Admin() {
  const { token, ready, user, onError } = useRequireLogin();
  const [events, setEvents] = useState<Json[] | null>(null);
  const [verify, setVerify] = useState<Json>(null);
  const [error, setError] = useState<unknown>(null);
  const [msg, setMsg] = useState("");
  const [txn, setTxn] = useState("");
  const [decision, setDecision] = useState("APPROVE");
  const [reason, setReason] = useState("");
  const isAdmin = user?.role === "admin";

  const load = useCallback(async () => {
    if (!token || !isAdmin) return;
    try {
      const a = await apiData("/admin/audit", { token });
      setEvents(Array.isArray(a) ? a : a.items ?? a.events ?? []);
    } catch (e) { if (!onError(e)) setError(e); }
  }, [token, isAdmin]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { void load(); }, [load]);

  async function doVerify() {
    try { setVerify(await apiData("/admin/audit/verify", { token })); } catch (e) { if (!onError(e)) setError(e); }
  }
  async function review(e: FormEvent) {
    e.preventDefault(); setError(null); setMsg("");
    try { await apiData(`/admin/review/${Number(txn)}`, { token, body: { decision, reason } }); setMsg(`Transaction ${txn}: ${decision} recorded.`); await load(); }
    catch (err) { if (!onError(err)) setError(err); }
  }
  async function reverse() {
    setError(null); setMsg("");
    try { await apiData(`/admin/reverse/${Number(txn)}`, { token, body: { reason } }); setMsg(`Transaction ${txn} reversed.`); await load(); }
    catch (err) { if (!onError(err)) setError(err); }
  }

  if (!ready || !token) return <Loading />;
  if (!isAdmin) return <div className="card"><h1 className="h1">Admin</h1><p>This page is for the admin demo user only.</p></div>;

  const pending = (events ?? []).filter((x) => String(x.event_type ?? x.action) === "TXN_PENDING_REVIEW");

  return (
    <div className="space-y-6">
      <h1 className="h1">Admin (SIMULATED)</h1>
      <ErrorNote error={error} />
      {msg && <p role="status" className="card text-sm">{msg}</p>}

      <section className="card space-y-3" aria-label="Review">
        <h2 className="h2">Review or reverse a transaction</h2>
        {pending.length > 0 && <p className="text-sm">Held for review: {pending.map((p) => String(p.entity ?? p.entity_id).replace("txn:", "#")).join(", ")}</p>}
        <form onSubmit={review} className="grid gap-3 sm:grid-cols-4 sm:items-end">
          <Field label="Transaction ID" htmlFor="rt"><input id="rt" className="input" inputMode="numeric" value={txn} onChange={(e) => setTxn(e.target.value)} required /></Field>
          <Field label="Decision" htmlFor="rd"><select id="rd" className="input" value={decision} onChange={(e) => setDecision(e.target.value)}><option>APPROVE</option><option>REJECT</option></select></Field>
          <Field label="Reason" htmlFor="rr"><input id="rr" className="input" value={reason} onChange={(e) => setReason(e.target.value)} maxLength={200} /></Field>
          <div className="flex gap-2"><button className="btn-primary">Submit</button><button type="button" className="btn-ghost" onClick={reverse} disabled={!txn}>Reverse</button></div>
        </form>
      </section>

      <section className="card space-y-3" aria-label="Audit log">
        <div className="flex items-center justify-between"><h2 className="h2">Audit log</h2><button className="btn-ghost" onClick={doVerify}>Verify hash chain</button></div>
        {verify && <p className="text-sm" role="status">{verify.valid === false || verify.ok === false ? "Chain BROKEN" : "Chain intact"} {verify.checked != null ? `(${verify.checked} events)` : ""}</p>}
        {!events ? <Loading /> : events.length === 0 ? <Empty>No events.</Empty> : (
          <div className="overflow-x-auto"><table className="w-full text-sm"><caption className="sr-only">Audit events</caption>
            <thead><tr className="text-left"><th>#</th><th>Time</th><th>Event</th><th>Entity</th></tr></thead>
            <tbody>{events.slice(-50).reverse().map((x, i) => <tr key={i}><td>{x.id}</td><td>{x.ts ?? x.created_at}</td><td>{x.event_type ?? x.action}</td><td>{x.entity ?? x.entity_id}</td></tr>)}</tbody></table></div>
        )}
      </section>
    </div>
  );
}
