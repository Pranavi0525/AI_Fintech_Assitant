"use client";
import { ChangeEvent, useState } from "react";
import Link from "next/link";
import { apiData, Json } from "@/lib/api";
import { inr } from "@/lib/format";
import { useRequireLogin } from "@/lib/session";
import { ErrorNote, Loading } from "@/components/ui";

const MAX_BYTES = 1_000_000;

function Stat({ label, value, tone }: { label: string; value: string; tone?: "ok" | "warn" }) {
  return (
    <div className="card">
      <p className="text-xs text-muted">{label}</p>
      <p className={`text-lg font-bold ${tone === "ok" ? "text-ok" : tone === "warn" ? "text-warn" : ""}`}>{value}</p>
    </div>
  );
}

export default function Statements() {
  const { token, ready, onError } = useRequireLogin();
  const [fileName, setFileName] = useState("");
  const [text, setText] = useState("");
  const [preview, setPreview] = useState<Json>(null);
  const [done, setDone] = useState<Json>(null);
  const [consent, setConsent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function choose(e: ChangeEvent<HTMLInputElement>) {
    const f = e.target.files?.[0];
    setPreview(null); setDone(null); setError(null); setConsent(false); setText(""); setFileName("");
    if (!f) return;
    if (f.size > MAX_BYTES) { setError(new Error("That file is larger than 1 MB. Export a shorter date range.")); return; }
    setFileName(f.name);
    setText(await f.text());
  }

  async function run(kind: "preview" | "import") {
    if (!token || !text) return;
    setBusy(true); setError(null);
    try {
      const d = await apiData(`/statements/${kind}`, { token, body: { csv_text: text, consent: kind === "import" ? consent : false } });
      if (kind === "preview") { setPreview(d); setDone(null); } else { setDone(d); setPreview(null); setConsent(false); }
    } catch (err) { if (!onError(err)) setError(err); }
    finally { setBusy(false); }
  }

  if (!ready || !token) return <Loading />;
  const c = preview?.counts;
  return (
    <div className="space-y-4">
      <h1 className="h1">Bank statement import</h1>
      <p className="text-sm text-muted">
        Upload a CSV exported from your bank. You see a preview first, and nothing is saved until you confirm.
        No bank login is used, and this is a simulated demo.
      </p>

      <div className="card space-y-3">
        <label htmlFor="csv" className="label">Statement file (.csv, up to 1 MB)</label>
        <input id="csv" type="file" accept=".csv,text/csv" className="input" onChange={choose} />
        {fileName && <p className="text-xs text-muted">Selected: {fileName}</p>}
        <button className="btn-primary" disabled={!text || busy} onClick={() => run("preview")}>
          {busy && !preview ? "Checking…" : "Preview (saves nothing)"}
        </button>
        <p className="text-xs text-muted">Dates are read day-first (05/11/2026 is 5 November). Rows that cannot be read are listed with a reason, never skipped silently.</p>
      </div>

      {error ? <ErrorNote error={error} /> : null}

      {preview && (
        <>
          <div className="grid gap-3 sm:grid-cols-4">
            <Stat label="Rows in file" value={String(preview.total_rows)} />
            <Stat label="Ready to import" value={String(c.accepted)} tone="ok" />
            <Stat label="Already stored (duplicates)" value={String(c.duplicates)} />
            <Stat label="Rejected" value={String(c.rejected)} tone={c.rejected ? "warn" : undefined} />
          </div>

          <div className="card text-sm">
            <p className="font-semibold">Columns found (header on line {preview.header_line})</p>
            <p className="text-muted">{Object.entries(preview.columns as Record<string, string>).map(([k, v]) => `${k}: “${v}”`).join(" · ")}</p>
            {(preview.notes as string[]).map((n) => <p key={n} className="mt-1 text-xs text-muted">{n}</p>)}
          </div>

          {c.accepted > 0 && (
            <div className="card overflow-x-auto">
              <h2 className="h2">Summary of rows that would be imported</h2>
              <p className="text-sm">
                Income {inr(preview.summary.totals.income)} · Spend {inr(preview.summary.totals.spend)} · Net {inr(preview.summary.totals.net_saved)}
                {preview.summary.totals.savings_rate_pct != null ? ` · Savings rate ${preview.summary.totals.savings_rate_pct}%` : ""}
              </p>
              <table className="mt-2 w-full text-sm">
                <thead><tr className="text-left"><th>Month</th><th>Income</th><th>Spend</th><th>Net</th></tr></thead>
                <tbody>{preview.summary.months.map((m: Json) => (
                  <tr key={m.month} className="border-t border-line"><td>{m.month}</td><td>{inr(m.income)}</td><td>{inr(m.spend)}</td><td>{inr(m.net_saved)}</td></tr>
                ))}</tbody>
              </table>
              <p className="mt-2 text-xs text-muted">Category-wise spending appears in your Dashboard budget analysis once the rows are imported.</p>
            </div>
          )}

          {c.accepted > 0 && (
            <div className="card overflow-x-auto">
              <h2 className="h2">First {preview.accepted.length} of {c.accepted} rows to import</h2>
              <table className="w-full text-sm">
                <thead><tr className="text-left"><th>Line</th><th>Date</th><th>Type</th><th>Amount</th><th>Description</th></tr></thead>
                <tbody>{preview.accepted.map((r: Json) => (
                  <tr key={r.row} className="border-t border-line"><td>{r.row}</td><td>{r.entry_date}</td><td>{r.kind}</td><td>{inr(r.amount)}</td><td>{r.description}</td></tr>
                ))}</tbody>
              </table>
            </div>
          )}

          {c.rejected > 0 && (
            <div className="card overflow-x-auto" role="region" aria-label="Rejected rows">
              <h2 className="h2">Rejected rows ({c.rejected}) — these will NOT be imported</h2>
              <table className="w-full text-sm">
                <thead><tr className="text-left"><th>Line</th><th>Reason</th><th>Row text</th></tr></thead>
                <tbody>{preview.rejected.map((r: Json) => (
                  <tr key={r.row} className="border-t border-line"><td>{r.row}</td><td className="text-warn">⚠ {r.reason}</td><td className="text-muted">{(r.raw as string[]).join(" | ")}</td></tr>
                ))}</tbody>
              </table>
              {c.rejected > preview.rejected.length && <p className="mt-2 text-xs text-muted">Showing the first {preview.rejected.length} rejected rows.</p>}
            </div>
          )}

          {c.accepted > 0 ? (
            <div className="card space-y-3">
              <label className="flex items-start gap-2 text-sm">
                <input type="checkbox" className="mt-1" checked={consent} onChange={(e) => setConsent(e.target.checked)} />
                <span>I agree to store these {c.accepted} rows in my account. {preview.retention_note}</span>
              </label>
              <button className="btn-primary" disabled={!consent || busy} onClick={() => run("import")}>
                {busy ? "Importing…" : `Import ${c.accepted} rows`}
              </button>
            </div>
          ) : (
            <p className="text-sm text-muted">Nothing new to import from this file.</p>
          )}
        </>
      )}

      {done && (
        <div className="card space-y-2" role="status">
          <p className="font-semibold text-ok">✔ Imported {done.imported} rows.</p>
          <p className="text-sm">{done.duplicates_skipped} already stored were skipped, and {done.rejected} rows were rejected.</p>
          <p className="text-sm">Net for the imported rows: {inr(done.summary.totals.net_saved)}. See the category breakdown on your <Link href="/dashboard" className="underline">Dashboard</Link>.</p>
        </div>
      )}
    </div>
  );
}
