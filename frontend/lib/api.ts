/** Typed client for the Phase 6 gateway. The browser talks ONLY to this gateway. */
export const API_BASE = (process.env.NEXT_PUBLIC_API_BASE ?? "http://127.0.0.1:8010").replace(/\/$/, "");

export class ApiError extends Error {
  status: number;
  module?: string;
  moduleOffline: boolean;
  constructor(message: string, status: number, module?: string, moduleOffline = false) {
    super(message);
    this.status = status;
    this.module = module;
    this.moduleOffline = moduleOffline;
  }
}

type Opts = { method?: "GET" | "POST" | "PUT" | "DELETE"; body?: unknown; token?: string | null; headers?: Record<string, string>; timeoutMs?: number };

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type Json = any;

export async function api(path: string, opts: Opts = {}): Promise<Json> {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), opts.timeoutMs ?? 150_000);
  const headers: Record<string, string> = { Accept: "application/json", ...(opts.headers ?? {}) };
  if (opts.body !== undefined) headers["Content-Type"] = "application/json";
  if (opts.token) headers["Authorization"] = `Bearer ${opts.token}`;
  let res: Response;
  try {
    res = await fetch(`${API_BASE}${path}`, {
      method: opts.method ?? (opts.body !== undefined ? "POST" : "GET"),
      headers,
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
      signal: ctl.signal,
      cache: "no-store",
    });
  } catch (e) {
    const aborted = e instanceof DOMException && e.name === "AbortError";
    throw new ApiError(
      aborted ? "The request timed out." : "Cannot reach the gateway on port 8010. Is it running?",
      0, "gateway", true,
    );
  } finally {
    clearTimeout(timer);
  }
  let json: Json = null;
  try { json = await res.json(); } catch { /* empty body */ }
  if (!res.ok) {
    const err = json?.error ?? {};
    const detail = typeof json?.detail === "string" ? json.detail : undefined;
    // The gateway's field-level validation errors carry no submitted values (never the password), so they are safe to show.
    const fields = Array.isArray(err.errors)
      ? err.errors.slice(0, 3).map((x: Json) => `${x?.loc?.[x.loc.length - 1] ?? "field"}: ${x?.msg ?? "invalid"}`).join("; ")
      : "";
    const message = (err.message ?? detail ?? `Request failed (${res.status})`) + (fields ? ` (${fields})` : "");
    throw new ApiError(message, res.status, err.module, !!err.module_offline);
  }
  return json;
}

/** Payments wraps successes as {simulated, notice, data}; other modules return the object itself. */
export async function apiData(path: string, opts: Opts = {}): Promise<Json> {
  const json = await api(path, opts);
  return json && typeof json === "object" && "data" in json ? json.data : json;
}

export type ModuleKey = "fraud" | "budget" | "investments" | "assistant" | "payments";
export type HealthResponse = {
  gateway: string;
  modules_online: number;
  modules_total: number;
  modules: Record<string, { status: string; label?: string; detail?: string; latency_ms?: number }>;
};

export type ChatCard = { type: string; data: Json };
export type ChatReply = {
  reply_text: string;
  intent: string;
  module: string;
  cards: ChatCard[];
  citations: Json[];
  module_status: Record<string, string>;
  disclaimer: string;
  modules_used?: string[];
  requires_login?: boolean;
  agent?: {
    framework: string;
    trace: string[];
    validation?: { status: string; checked?: number; unsupported?: string[] } | null;
    memory: string;
    requires_confirmation?: boolean;
    answer_source?: string;
  };
};

export const DEMO_USERS = ["asha_demo", "ravi_demo", "meera_demo", "admin_demo"];
