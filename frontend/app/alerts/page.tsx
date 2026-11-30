"use client";
import { useCallback, useEffect, useState } from "react";
import { api, apiData, Json } from "@/lib/api";
import { inr } from "@/lib/format";
import { useRequireLogin } from "@/lib/session";
import { Empty, ErrorNote, Loading, Severity } from "@/components/ui";

export default function Alerts() {
  const { token, ready, onError } = useRequireLogin();
  const [rem, setRem] = useState<Json>(null);
  const [alerts, setAlerts] = useState<Json[] | null>(null);
  const [alertsErr, setAlertsErr] = useState<unknown>(null);
  const [error, setError] = useState<unknown>(null);

  const load = useCallback(async () => {
    if (!token) return;
    try { setRem(await apiData("/reminders", { token })); } catch (e) { if (!onError(e)) setError(e); }
    try { const a = await api("/analyze-me", { token }); setAlerts(a?.data?.alerts ?? []); }
    catch (e) { if (!onError(e)) setAlertsErr(e); }
  }, [token]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { void load(); }, [load]);

  async function done(id: number) {
    try { await apiData(`/reminders/${id}/done`, { token, method: "POST" }); await load(); }
    catch (e) { if (!onError(e)) setError(e); }
  }

  if (!ready || !token) return <Loading />;
  return (
    <div className="space-y-6">
      <h1 className="h1">Alerts and reminders</h1>
      <ErrorNote error={error} />
      <section className="card space-y-2" aria-label="Bill reminders">
        <h2 className="h2">Bill reminders</h2>
        {!rem ? <Loading /> : (
          <>
            {(rem.overdue ?? []).length === 0 && (rem.upcoming ?? []).length === 0 && <Empty>Nothing overdue or due soon.</Empty>}
            <ul className="space-y-2 text-sm">
              {(rem.overdue ?? []).map((b: Json) => (
                <li key={`o${b.bill_id}`} className="flex flex-wrap items-center gap-2"><Severity level="high" /> {b.biller}: {inr(b.amount)}, overdue since {b.due_date}
                  {b.reminder_id && <button className="btn-ghost" onClick={() => done(b.reminder_id)}>Mark done</button>}</li>
              ))}
              {(rem.upcoming ?? []).map((b: Json) => (
                <li key={`u${b.bill_id}`} className="flex flex-wrap items-center gap-2"><Severity level="low" /> {b.biller}: {inr(b.amount)}, due {b.due_date} (in {b.days_until_due} days)
                  {b.reminder_id && <button className="btn-ghost" onClick={() => done(b.reminder_id)}>Mark done</button>}</li>
              ))}
            </ul>
            {(rem.suggested_recurring ?? []).length > 0 && (
              <div className="pt-2 text-sm"><h3 className="font-semibold">Looks recurring</h3>
                <ul className="list-disc pl-5">{rem.suggested_recurring.map((s: Json, i: number) => <li key={i}>{s.biller}: about {inr(s.typical_amount)} {String(s.cadence).toLowerCase()}, last paid {s.last_paid}, suggested next due {s.suggested_next_due}</li>)}</ul>
              </div>
            )}
          </>
        )}
      </section>
      <section className="card space-y-2" aria-label="Budget alerts">
        <h2 className="h2">Budget alerts</h2>
        {alertsErr !== null && <ErrorNote error={alertsErr} />}
        {alerts === null && alertsErr === null ? <Loading /> : alerts && alerts.length === 0 ? <Empty>No budget alerts.</Empty> : (
          <ul className="space-y-2 text-sm">{alerts?.map((a, i) => <li key={i}><Severity level={a.severity} /> {a.message}</li>)}</ul>
        )}
      </section>
    </div>
  );
}
