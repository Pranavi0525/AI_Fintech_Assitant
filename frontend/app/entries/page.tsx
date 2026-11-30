"use client";
import { FormEvent, useCallback, useEffect, useState } from "react";
import { apiData, Json } from "@/lib/api";
import { inr } from "@/lib/format";
import { useRequireLogin } from "@/lib/session";
import { Empty, ErrorNote, Loading } from "@/components/ui";

const today = () => new Date().toISOString().slice(0, 10);
const blank = () => ({ entry_date: today(), kind: "debit", amount: "", description: "", category: "" });

export default function Entries() {
  const { token, ready, onError } = useRequireLogin();
  const [items, setItems] = useState<Json[] | null>(null);
  const [cats, setCats] = useState<string[]>([]);
  const [month, setMonth] = useState("");
  const [form, setForm] = useState(blank());
  const [editing, setEditing] = useState<number | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    if (!token) return;
    try {
      const d = await apiData(`/entries${month ? `?month=${month}` : ""}`, { token });
      setItems(d?.items ?? []); setCats(d?.categories ?? []);
    } catch (e) { if (!onError(e)) setError(e); }
  }, [token, month]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { void load(); }, [load]);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null); setNote(""); setBusy(true);
    const body = { ...form, amount: form.amount.trim(), description: form.description.trim(), category: form.category || null };
    try {
      if (editing !== null) {
        await apiData(`/entries/${editing}`, { token, method: "PUT", body });
        setNote("Changes saved."); setEditing(null);
      } else {
        await apiData("/entries", { token, method: "POST", body });
        setNote("Entry added.");
      }
      setForm((f) => ({ ...blank(), entry_date: f.entry_date }));
      await load();
    } catch (err) { if (!onError(err)) setError(err); }
    finally { setBusy(false); }
  }

  async function remove(e: Json) {
    if (!window.confirm(`Delete "${e.description}" (${inr(e.amount)})?`)) return;
    setError(null); setNote("");
    try { await apiData(`/entries/${e.id}`, { token, method: "DELETE" }); setNote("Entry deleted."); await load(); }
    catch (err) { if (!onError(err)) setError(err); }
  }

  function startEdit(e: Json) {
    setEditing(e.id); setNote(""); setError(null);
    setForm({ entry_date: e.entry_date, kind: e.kind, amount: String(e.amount), description: e.description, category: e.category ?? "" });
  }

  if (!ready || !token) return <Loading />;
  return (
    <div className="space-y-4">
      <h1 className="h1">Manual entries</h1>
      <p className="text-sm text-muted">Record income and spending that did not go through the simulated payments (salary, cash, rent). These notes are stored only in the gateway, never move money, and feed your budget, dashboard and yearly summary.</p>

      <form onSubmit={submit} className="card grid gap-3 sm:grid-cols-6" aria-label={editing !== null ? "Edit entry form" : "Add entry form"}>
        <h2 className="h2 sm:col-span-6">{editing !== null ? `Editing entry #${editing}` : "Add an entry"}</h2>
        <div><label htmlFor="en-date" className="label">Date</label><input id="en-date" type="date" className="input" value={form.entry_date} onChange={(e) => setForm({ ...form, entry_date: e.target.value })} required /></div>
        <div><label htmlFor="en-kind" className="label">Type</label>
          <select id="en-kind" className="input" value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}>
            <option value="debit">Spending (debit)</option><option value="credit">Income (credit)</option></select></div>
        <div><label htmlFor="en-amt" className="label">Amount (Rs)</label><input id="en-amt" inputMode="decimal" className="input" value={form.amount} onChange={(e) => setForm({ ...form, amount: e.target.value })} required /></div>
        <div className="sm:col-span-2"><label htmlFor="en-desc" className="label">Description</label><input id="en-desc" className="input" maxLength={100} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} required /></div>
        <div><label htmlFor="en-cat" className="label">Category</label>
          <select id="en-cat" className="input" value={form.category} onChange={(e) => setForm({ ...form, category: e.target.value })}>
            <option value="">Auto / none</option>{cats.map((c) => <option key={c} value={c}>{c}</option>)}</select></div>
        <div className="flex gap-2 sm:col-span-6">
          <button className="btn-primary" disabled={busy}>{editing !== null ? "Save changes" : "Add entry"}</button>
          {editing !== null && <button type="button" className="btn-ghost" onClick={() => { setEditing(null); setForm(blank()); }}>Cancel</button>}
        </div>
      </form>
      {note && <p role="status" className="rounded-lg border border-ok/50 bg-ok/10 p-3 text-sm"><span aria-hidden>✓ </span>{note}</p>}
      <ErrorNote error={error} />

      <div className="flex flex-wrap items-end justify-between gap-3">
        <h2 className="h2">Your entries ({items?.length ?? 0})</h2>
        <div><label htmlFor="en-month" className="label">Month</label><input id="en-month" type="month" className="input" value={month} onChange={(e) => setMonth(e.target.value)} /></div>
      </div>
      {items === null ? <Loading /> : items.length === 0 ? <Empty>No manual entries yet. Add your salary or a cash expense above.</Empty> : (
        <div className="card overflow-x-auto p-0">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-line text-muted"><tr><th className="p-3">Date</th><th className="p-3">Description</th><th className="p-3">Category</th><th className="p-3">Type</th><th className="p-3 text-right">Amount</th><th className="p-3"><span className="sr-only">Actions</span></th></tr></thead>
            <tbody>{items.map((e) => (
              <tr key={e.id} className="border-b border-line last:border-0">
                <td className="p-3">{e.entry_date}</td><td className="p-3">{e.description}</td><td className="p-3">{e.category ?? "–"}</td>
                <td className="p-3"><span className={`chip ${e.kind === "credit" ? "border-ok text-ok" : "border-line"}`}><span aria-hidden>{e.kind === "credit" ? "▲" : "▼"}</span>{e.kind === "credit" ? "Income" : "Spending"}</span></td>
                <td className="p-3 text-right">{inr(e.amount)}</td>
                <td className="flex gap-2 p-3">
                  <button className="btn-ghost" aria-label={`Edit ${e.description}`} onClick={() => startEdit(e)}>Edit</button>
                  <button className="btn-ghost" aria-label={`Delete ${e.description}`} onClick={() => remove(e)}>Delete</button>
                </td>
              </tr>))}</tbody>
          </table>
        </div>
      )}
    </div>
  );
}
