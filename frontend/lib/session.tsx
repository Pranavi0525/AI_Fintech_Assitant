"use client";
import { createContext, useCallback, useContext, useEffect, useMemo, useState, ReactNode } from "react";
import { useRouter } from "next/navigation";
import { api, ApiError } from "./api";

export type User = { id: number; username: string; role: string };
type Ctx = {
  token: string | null;
  user: User | null;
  ready: boolean;
  login: (username: string, password: string) => Promise<void>;
  logout: () => void;
};

const SessionCtx = createContext<Ctx | null>(null);
const KEY = "fintech_session_v1";

/** Token lives in memory and sessionStorage (cleared when the tab closes). Trade-off: sessionStorage is readable by
 *  any script on this origin, so an XSS bug would expose it; httpOnly cookies avoid that but need server support.
 *  Acceptable for a simulated demo; tokens expire after 30 minutes. */
export function SessionProvider({ children }: { children: ReactNode }) {
  const [token, setToken] = useState<string | null>(null);
  const [user, setUser] = useState<User | null>(null);
  const [ready, setReady] = useState(false);

  useEffect(() => {
    try {
      const raw = sessionStorage.getItem(KEY);
      if (raw) {
        const s = JSON.parse(raw);
        if (s?.token && s?.user) { setToken(s.token); setUser(s.user); }
      }
    } catch { /* storage unavailable: stay logged out */ }
    setReady(true);
  }, []);

  const login = useCallback(async (username: string, password: string) => {
    const res = await api("/auth/login", { body: { username, password } });
    const d = res?.data ?? res;
    if (!d?.access_token || !d?.user) throw new ApiError("Unexpected login response.", 500);
    setToken(d.access_token);
    setUser(d.user);
    try { sessionStorage.setItem(KEY, JSON.stringify({ token: d.access_token, user: d.user })); } catch { /* ignore */ }
  }, []);

  const logout = useCallback(() => {
    setToken(null); setUser(null);
    try { sessionStorage.removeItem(KEY); } catch { /* ignore */ }
  }, []);

  const value = useMemo(() => ({ token, user, ready, login, logout }), [token, user, ready, login, logout]);
  return <SessionCtx.Provider value={value}>{children}</SessionCtx.Provider>;
}

export function useSession(): Ctx {
  const c = useContext(SessionCtx);
  if (!c) throw new Error("useSession must be used inside SessionProvider");
  return c;
}

/** Redirects to /login when there is no session; handles expired tokens (401). */
export function useRequireLogin() {
  const s = useSession();
  const router = useRouter();
  useEffect(() => {
    if (s.ready && !s.token) router.replace("/login");
  }, [s.ready, s.token, router]);
  const onError = useCallback((e: unknown) => {
    if (e instanceof ApiError && e.status === 401) { s.logout(); router.replace("/login"); return true; }
    return false;
  }, [s, router]);
  return { ...s, onError };
}
