"use client";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { ReactNode, useEffect, useState } from "react";
import { api, HealthResponse } from "@/lib/api";
import { useSession } from "@/lib/session";

const NAV = [
  { href: "/dashboard", label: "Dashboard" },
  { href: "/chat", label: "Chat" },
  { href: "/pay", label: "Pay" },
  { href: "/transactions", label: "Transactions" },
  { href: "/entries", label: "Entries" },
  { href: "/budget", label: "Budget" },
  { href: "/yearly", label: "Yearly" },
  { href: "/invest", label: "Invest" },
  { href: "/loan", label: "Loan" },
  { href: "/statements", label: "Statements" },
  { href: "/planning", label: "Planning" },
  { href: "/alerts", label: "Alerts" },

];

export function ModuleStrip() {
  const [h, setH] = useState<HealthResponse | null>(null);
  const [down, setDown] = useState(false);
  useEffect(() => {
    let live = true;
    const load = () => api("/health", { timeoutMs: 8000 }).then((r) => { if (live) { setH(r); setDown(false); } }).catch(() => live && setDown(true));
    load();
    const t = setInterval(load, 30000);
    return () => { live = false; clearInterval(t); };
  }, []);
  if (down) return <p role="status" className="text-xs text-bad">▲ Gateway offline (port 8010)</p>;
  if (!h) return <p role="status" className="text-xs text-muted">Checking modules…</p>;
  return (
    <ul className="flex flex-wrap gap-1.5" aria-label="Module status">
      {Object.entries(h.modules).map(([k, m]) => {
        const on = m.status === "online";
        return (
          <li key={k} className={`chip ${on ? "border-ok text-ok" : "border-bad text-bad"}`}>
            <span aria-hidden>{on ? "●" : "○"}</span>{m.label ?? k}: {on ? "online" : "offline"}
          </li>
        );
      })}
    </ul>
  );
}

export function Shell({ children }: { children: ReactNode }) {
  const path = usePathname();
  const router = useRouter();
  const { user, token, logout, ready } = useSession();
  const items = user?.role === "admin" ? [...NAV, { href: "/admin", label: "Admin" }] : NAV;
  return (
    <div className="flex min-h-screen flex-col">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-50 focus:rounded focus:bg-surface focus:p-2">Skip to content</a>
      <div role="note" className="bg-warn/15 px-4 py-1.5 text-center text-xs font-semibold text-ink">
        SIMULATED: Simulated payments for demonstration only. No real money moves.
      </div>
      <header className="border-b border-line bg-surface">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-6 gap-y-2 px-4 py-3">
          <Link href="/dashboard" className="text-lg font-bold">FinTech Assistant</Link>
          {token && (
            <nav aria-label="Main" className="flex flex-wrap gap-1">
              {items.map((n) => {
                const active = path?.startsWith(n.href);
                return (
                  <Link key={n.href} href={n.href} aria-current={active ? "page" : undefined}
                    className={`rounded-md px-3 py-1.5 text-sm font-medium ${active ? "bg-brand text-brand-ink" : "hover:bg-bg"}`}>
                    {n.label}
                  </Link>
                );
              })}
            </nav>
          )}
          <div className="ml-auto flex items-center gap-3 text-sm">
            {ready && user ? (
              <>
                <span className="text-muted">{user.username} ({user.role})</span>
                <button className="btn-ghost" onClick={() => { logout(); router.replace("/login"); }}>Log out</button>
              </>
            ) : null}
          </div>
        </div>
        <div className="mx-auto max-w-6xl px-4 pb-2"><ModuleStrip /></div>
      </header>
      <main id="main" className="mx-auto w-full max-w-6xl flex-1 px-4 py-6">{children}</main>
      <footer className="border-t border-line bg-surface px-4 py-4 text-xs text-muted">
        <div className="mx-auto max-w-6xl space-y-1">
          <p>Educational insights only, not licensed investment advice. Past performance does not guarantee future returns. This is not SEBI-registered advice.</p>
          <p>Simulated payments for demonstration only. No real money moves and no real bank, UPI or KYC integration exists in this system.</p>
        </div>
      </footer>
    </div>
  );
}
