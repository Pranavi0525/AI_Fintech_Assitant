"use client";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useSession } from "@/lib/session";

// Add a link here when its page exists.
const LINKS: { href: string; label: string; admin?: boolean }[] = [
  { href: "/dashboard", label: "Dashboard" },
  { href: "/chat", label: "Chat" },
  { href: "/pay", label: "Pay" },
  { href: "/transactions", label: "Transactions" },
];

export default function Nav() {
  const { user, token, logout } = useSession();
  const path = usePathname();
  const router = useRouter();
  return (
    <header className="flex flex-wrap items-center gap-4 border-b border-slate-200 bg-white px-4 py-3">
      <span className="font-semibold">FinTech Assistant</span>
      {token && (
        <nav className="flex gap-3 text-sm">
          {LINKS.filter((l) => !l.admin || user?.role === "admin").map((l) => (
            <Link key={l.href} href={l.href}
              className={path === l.href ? "font-medium text-blue-700" : "text-slate-600 hover:text-slate-900"}>
              {l.label}
            </Link>
          ))}
        </nav>
      )}
      <div className="ml-auto flex items-center gap-3 text-sm">
        {user && <span className="text-slate-600">{user.username} ({user.role})</span>}
        {token && <button onClick={() => { logout(); router.replace("/login"); }} className="text-blue-700 hover:underline">Log out</button>}
      </div>
    </header>
  );
}
