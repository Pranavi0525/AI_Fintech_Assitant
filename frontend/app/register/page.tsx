"use client";
import Link from "next/link";
import { FormEvent, useState } from "react";
import { useRouter } from "next/navigation";
import { api } from "@/lib/api";
import { useSession } from "@/lib/session";
import { ErrorNote, Field } from "@/components/ui";

/** Client-side hints only; the payments module is the authority on username and password rules. */
function problems(name: string, user: string, pw: string, pw2: string): string[] {
  const out: string[] = [];
  if (!name.trim()) out.push("Full name: required.");
  if (!/^[A-Za-z0-9_]{3,32}$/.test(user)) out.push("Username: 3-32 characters, letters, digits or underscore.");
  if (pw.length < 8) out.push("Password: at least 8 characters.");
  if (pw !== pw2) out.push("Passwords do not match.");
  return out;
}

export default function RegisterPage() {
  const { login } = useSession();
  const router = useRouter();
  const [fullName, setFullName] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [hints, setHints] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    const p = problems(fullName, username.trim(), password, confirm);
    setHints(p);
    if (p.length) return;
    setBusy(true);
    try {
      await api("/auth/register", { body: { username: username.trim(), password, full_name: fullName.trim() } });
      await login(username.trim(), password);
      router.replace("/dashboard");
    } catch (err) { setError(err); }
    finally { setBusy(false); }
  }

  return (
    <div className="mx-auto max-w-md space-y-6">
      <div>
        <h1 className="h1">Create a demo account</h1>
        <p className="mt-1 text-sm text-muted">SIMULATED bank account with a fake opening balance. Do not use a real password.</p>
      </div>
      <form onSubmit={submit} className="card space-y-4" aria-label="Register form" noValidate>
        <Field label="Full name" htmlFor="rn"><input id="rn" className="input" value={fullName} onChange={(e) => setFullName(e.target.value)} autoComplete="name" maxLength={80} /></Field>
        <Field label="Username" htmlFor="ru" hint="3-32 characters: letters, digits, underscore."><input id="ru" className="input" value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" maxLength={32} /></Field>
        <Field label="Password" htmlFor="rp" hint="At least 8 characters."><input id="rp" type="password" className="input" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="new-password" maxLength={128} /></Field>
        <Field label="Confirm password" htmlFor="rc"><input id="rc" type="password" className="input" value={confirm} onChange={(e) => setConfirm(e.target.value)} autoComplete="new-password" maxLength={128} /></Field>
        {hints.length > 0 && (
          <ul id="register-errors" role="alert" className="list-disc space-y-1 rounded-lg border border-warn/50 bg-warn/10 p-3 pl-7 text-sm">
            {hints.map((h) => <li key={h}><span aria-hidden>! </span>{h}</li>)}
          </ul>
        )}
        <ErrorNote error={error} />
        <button className="btn-primary w-full" disabled={busy}>{busy ? "Creating…" : "Create account"}</button>
        <p className="text-sm text-muted">Already registered? <Link className="underline" href="/login">Log in</Link></p>
      </form>
    </div>
  );
}
