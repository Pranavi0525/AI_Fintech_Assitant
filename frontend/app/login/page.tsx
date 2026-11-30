"use client";
import { FormEvent, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useSession } from "@/lib/session";
import { DEMO_USERS } from "@/lib/api";
import { ErrorNote, Field } from "@/components/ui";

export default function LoginPage() {
  const { login } = useSession();
  const router = useRouter();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setError(null);
    try { await login(username.trim(), password); router.replace("/dashboard"); }
    catch (err) { setError(err); }
    finally { setBusy(false); }
  }

  return (
    <div className="mx-auto max-w-md space-y-6">
      <div>
        <h1 className="h1">Log in</h1>
        <p className="mt-1 text-sm text-muted">Demo accounts only. Everything here is SIMULATED.</p>
      </div>
      <form onSubmit={submit} className="card space-y-4" aria-label="Log in form">
        <Field label="Username" htmlFor="u">
          <input id="u" className="input" value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" required list="demo-users" />
          <datalist id="demo-users">{DEMO_USERS.map((u) => <option key={u} value={u} />)}</datalist>
        </Field>
        <Field label="Password" htmlFor="p" hint="Demo password: see DEMO_PASSWORD in src\phase5\config.py.">
          <input id="p" type="password" className="input" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" required />
        </Field>
        <ErrorNote error={error} />
        <button className="btn-primary w-full" disabled={busy}>{busy ? "Logging in…" : "Log in"}</button>
        <p className="text-sm text-muted">New here? <Link className="underline" href="/register">Create a demo account</Link></p>
      </form>
      <section className="card space-y-2" aria-label="Demo users">
        <h2 className="h2">Demo users (SIMULATED)</h2>
        <p className="text-sm text-muted">Click a name to fill the username, then type the demo password.</p>
        <div className="flex flex-wrap gap-2">
          {DEMO_USERS.map((u) => (
            <button key={u} type="button" className="btn-ghost" onClick={() => setUsername(u)}>{u}{u === "admin_demo" ? " (admin)" : ""}</button>
          ))}
        </div>
      </section>
    </div>
  );
}
