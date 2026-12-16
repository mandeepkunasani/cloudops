const TOKEN_KEY = "app.token";
const WS_KEY = "app.workspace";

export class ApiError extends Error {
  status: number;
  code?: string;
  constructor(status: number, message: string, code?: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
  get notConfigured() {
    return this.code === "not_configured";
  }
}

function safeGet(k: string): string | null {
  try {
    return localStorage.getItem(k);
  } catch {
    return null;
  }
}
function safeSet(k: string, v: string | null) {
  try {
    if (v === null) localStorage.removeItem(k);
    else localStorage.setItem(k, v);
  } catch {
    /* storage unavailable */
  }
}

export const session = {
  get token() { return safeGet(TOKEN_KEY); },
  set token(v: string | null) { safeSet(TOKEN_KEY, v); },
  get workspace() { return safeGet(WS_KEY); },
  set workspace(v: string | null) { safeSet(WS_KEY, v); },
};

function parseDetail(detail: unknown): { message: string; code?: string } {
  if (!detail) return { message: "Request failed" };
  if (typeof detail === "string") return { message: detail };
  if (Array.isArray(detail)) {
    return { message: detail.map((d: { loc?: unknown[]; msg?: string }) => `${(d.loc ?? []).slice(1).join(".")}: ${d.msg}`).join("; ") };
  }
  const d = detail as { message?: string; error?: string };
  return { message: d.message ?? JSON.stringify(detail), code: d.error };
}

export async function api<T = unknown>(path: string, opts: { method?: string; body?: unknown; raw?: boolean; form?: FormData } = {}): Promise<T> {
  const headers: Record<string, string> = {};
  if (session.token) headers.Authorization = `Bearer ${session.token}`;
  if (session.workspace) headers["X-Workspace-ID"] = session.workspace;
  let body: BodyInit | undefined;
  if (opts.form) body = opts.form;
  else if (opts.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(opts.body);
  }
  const res = await fetch(path, { method: opts.method ?? (body ? "POST" : "GET"), headers, body });
  if (res.status === 401 && !path.endsWith("/auth/login")) {
    session.token = null;
    window.dispatchEvent(new Event("auth:logout"));
  }
  if (!res.ok) {
    let parsed = { message: res.statusText } as { message: string; code?: string };
    try {
      parsed = parseDetail((await res.json()).detail);
    } catch {
      /* non-JSON error */
    }
    throw new ApiError(res.status, parsed.message, parsed.code);
  }
  if (opts.raw) return (await res.text()) as T;
  if (res.status === 204) return undefined as T;
  const ct = res.headers.get("content-type") ?? "";
  return (ct.includes("json") ? res.json() : res.text()) as Promise<T>;
}

export function fmtDate(v?: string | null) {
  if (!v) return "—";
  const d = new Date(v);
  return isNaN(d.getTime()) ? v : d.toLocaleString();
}

export function timeAgo(v?: string | null) {
  if (!v) return "—";
  const s = (Date.now() - new Date(v).getTime()) / 1000;
  if (s < 60) return `${Math.max(0, Math.round(s))}s ago`;
  if (s < 3600) return `${Math.round(s / 60)}m ago`;
  if (s < 86400) return `${Math.round(s / 3600)}h ago`;
  return `${Math.round(s / 86400)}d ago`;
}

export function num(v: number | null | undefined, digits = 1) {
  return v === null || v === undefined || Number.isNaN(v) ? "—" : v.toLocaleString(undefined, { maximumFractionDigits: digits });
}
