// Small typed fetch client. Access + refresh tokens live in localStorage.
const BASE = "/api";

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

const store = {
  get(k: string) {
    try { return localStorage.getItem(k); } catch { return null; }
  },
  set(k: string, v: string | null) {
    try { v === null ? localStorage.removeItem(k) : localStorage.setItem(k, v); } catch { /* ignore */ }
  },
};

export const tokens = {
  get access() { return store.get("access_token"); },
  get refresh() { return store.get("refresh_token"); },
  save(access: string, refresh?: string) {
    store.set("access_token", access);
    if (refresh) store.set("refresh_token", refresh);
  },
  clear() { store.set("access_token", null); store.set("refresh_token", null); },
};

async function tryRefresh(): Promise<boolean> {
  const rt = tokens.refresh;
  if (!rt) return false;
  const r = await fetch(`${BASE}/auth/refresh`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ refresh_token: rt }),
  });
  if (!r.ok) return false;
  const data = await r.json();
  tokens.save(data.access_token, data.refresh_token);
  return true;
}

export async function api<T = any>(path: string, opts: RequestInit & { json?: unknown } = {}, retried = false): Promise<T> {
  const headers: Record<string, string> = { ...(opts.headers as Record<string, string>) };
  if (tokens.access) headers["Authorization"] = `Bearer ${tokens.access}`;
  let body = opts.body;
  if (opts.json !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(opts.json);
  }
  const res = await fetch(`${BASE}${path}`, { ...opts, headers, body });
  if (res.status === 401 && !retried && path !== "/auth/login" && (await tryRefresh())) {
    return api<T>(path, opts, true);
  }
  if (!res.ok) {
    let msg = res.statusText;
    try {
      const j = await res.json();
      msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail ?? j);
    } catch { /* not json */ }
    if (res.status === 401) tokens.clear();
    throw new ApiError(res.status, msg);
  }
  if (res.status === 204) return undefined as T;
  const ct = res.headers.get("content-type") || "";
  return (ct.includes("application/json") ? res.json() : res.text()) as Promise<T>;
}

export async function download(path: string, filename: string) {
  const res = await fetch(`${BASE}${path}`, { headers: tokens.access ? { Authorization: `Bearer ${tokens.access}` } : {} });
  if (!res.ok) throw new ApiError(res.status, "Download failed");
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

export function upload<T = any>(path: string, file: File, extra: Record<string, string> = {}) {
  const fd = new FormData();
  fd.append("file", file);
  Object.entries(extra).forEach(([k, v]) => fd.append(k, v));
  return api<T>(path, { method: "POST", body: fd });
}
