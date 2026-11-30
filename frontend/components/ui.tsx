"use client";
import { ReactNode } from "react";
import { ApiError } from "@/lib/api";

export function ErrorNote({ error }: { error: unknown }) {
  if (!error) return null;
  const e = error instanceof ApiError ? error : null;
  const msg = e ? e.message : error instanceof Error ? error.message : String(error);
  return (
    <div role="alert" className="rounded-lg border border-bad/50 bg-bad/10 p-3 text-sm">
      <strong className="text-bad">{e?.moduleOffline ? "Module offline: " : "Error: "}</strong>
      {msg}
      {e?.moduleOffline && <span className="block text-muted">The rest of the app keeps working.</span>}
    </div>
  );
}

export function Loading({ label = "Loading" }: { label?: string }) {
  return <p role="status" className="text-sm text-muted">{label}…</p>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="rounded-lg border border-dashed border-line p-4 text-sm text-muted">{children}</p>;
}

const DECISION: Record<string, { cls: string; icon: string; text: string }> = {
  ALLOW: { cls: "border-ok text-ok", icon: "✓", text: "ALLOW" },
  REVIEW: { cls: "border-warn text-warn", icon: "!", text: "REVIEW" },
  BLOCK: { cls: "border-bad text-bad", icon: "✕", text: "BLOCK" },
  UNAVAILABLE: { cls: "border-warn text-warn", icon: "?", text: "UNAVAILABLE" },
  NOT_SCREENED: { cls: "border-line text-muted", icon: "–", text: "NOT SCREENED" },
};
/** Colour AND icon AND text, so the meaning never depends on colour alone. */
export function DecisionBadge({ decision }: { decision?: string | null }) {
  const d = DECISION[String(decision ?? "")] ?? { cls: "border-line text-muted", icon: "–", text: String(decision ?? "n/a") };
  return <span className={`chip ${d.cls}`}><span aria-hidden>{d.icon}</span>{d.text}</span>;
}

const STATUS: Record<string, string> = {
  COMPLETED: "border-ok text-ok", BLOCKED: "border-bad text-bad", FAILED: "border-bad text-bad",
  PENDING_REVIEW: "border-warn text-warn", REVERSED: "border-line text-muted",
};
export function StatusBadge({ status }: { status?: string | null }) {
  const s = String(status ?? "");
  return <span className={`chip ${STATUS[s] ?? "border-line text-muted"}`}>{s.replace("_", " ") || "n/a"}</span>;
}

const SEV: Record<string, { cls: string; icon: string }> = {
  high: { cls: "border-bad text-bad", icon: "▲" },
  medium: { cls: "border-warn text-warn", icon: "◆" },
  low: { cls: "border-line text-muted", icon: "●" },
};
export function Severity({ level }: { level?: string }) {
  const s = SEV[String(level)] ?? SEV.low;
  return <span className={`chip ${s.cls}`}><span aria-hidden>{s.icon}</span>{level ?? "info"}</span>;
}

export function Field({ label, htmlFor, children, hint }: { label: string; htmlFor: string; children: ReactNode; hint?: string }) {
  return (
    <div>
      <label htmlFor={htmlFor} className="label">{label}</label>
      {children}
      {hint && <p className="mt-1 text-xs text-muted">{hint}</p>}
    </div>
  );
}

/** Renders any JSON value readably (used where a module's exact shape is not fixed). */
export function KeyValues({ data, depth = 0 }: { data: unknown; depth?: number }) {
  if (data === null || data === undefined) return <span className="text-muted">n/a</span>;
  if (typeof data !== "object") return <span>{String(data)}</span>;
  if (Array.isArray(data)) {
    if (data.length === 0) return <span className="text-muted">none</span>;
    return (
      <ul className="ml-4 list-disc space-y-1">
        {data.slice(0, 30).map((v, i) => <li key={i}><KeyValues data={v} depth={depth + 1} /></li>)}
      </ul>
    );
  }
  const entries = Object.entries(data as Record<string, unknown>);
  return (
    <dl className={`grid grid-cols-1 gap-x-4 gap-y-1 sm:grid-cols-[minmax(10rem,auto)_1fr] ${depth ? "ml-2" : ""}`}>
      {entries.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-sm font-medium text-muted">{k.replace(/_/g, " ")}</dt>
          <dd className="text-sm"><KeyValues data={v} depth={depth + 1} /></dd>
        </div>
      ))}
    </dl>
  );
}
