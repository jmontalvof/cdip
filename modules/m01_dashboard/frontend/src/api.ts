// Same-origin client for the M01 backend. The browser never talks to M00 directly.
import { t } from "./i18n";
import type { AdminSettings, AdminUser, AuditEvent, DashboardEvent, IamUser, LlmCandidate, LlmConfigResponse, LlmConfigView, LlmHistory,
  LlmTest, ModuleDetailResponse, Overview, PlatformMetrics, StorageSettings, StorageSettingsInput } from "./types";

const TIMEOUT_MS = 8000;

// crypto.randomUUID() exists only in secure contexts (HTTPS/localhost); getRandomValues works everywhere.
export function correlationId(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return `ui-${Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("")}`;
}

async function getJson<T>(path: string): Promise<T> {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), TIMEOUT_MS);
  try {
    const res = await fetch(path, { headers: { "X-Correlation-ID": correlationId(), Accept: "application/json" }, signal: ctrl.signal });
    if (!res.ok) throw new Error(t("app.httpError", { status: res.status, path }));
    return (await res.json()) as T;
  } catch (e) {
    if (e instanceof DOMException && e.name === "AbortError") throw new Error(t("app.timeout"));
    if (e instanceof TypeError) throw new Error(t("app.network"));
    throw e;
  } finally {
    clearTimeout(timer);
  }
}

export const api = {
  overview: () => getJson<Overview>("/api/v1/overview"),
  events: (limit = 100) => getJson<{ events: DashboardEvent[] }>(`/api/v1/events?limit=${limit}`),
  module: (id: string) => getJson<ModuleDetailResponse>(`/api/v1/modules/${encodeURIComponent(id)}`),
  config: () => getJson<{ assistant_portal_url: string | null }>("/api/v1/config"),
};

// ---------------------------------------------------------------- administration (/api/v2, admin session cookie)
export class ApiError extends Error {
  constructor(message: string, readonly status: number, readonly code: string) { super(message); }
}
export const UNAUTHENTICATED_EVENT = "cdip:admin-unauthenticated";

async function call<T>(method: string, path: string, body?: unknown, timeoutMs = 15000): Promise<T> {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  const headers: Record<string, string> = { "X-Correlation-ID": correlationId(), Accept: "application/json" };
  if (method !== "GET") headers["X-CDIP-Request"] = "1";
  if (body !== undefined) headers["Content-Type"] = "application/json";
  try {
    const res = await fetch(path, { method, headers, credentials: "same-origin", signal: ctrl.signal,
      body: body === undefined ? undefined : JSON.stringify(body) });
    if (!res.ok) {
      let message = t("app.httpError", { status: res.status, path });
      let code = "http_error";
      try { const b = await res.json(); message = b?.error?.message ?? message; code = b?.error?.code ?? code; } catch { /* not JSON */ }
      if (res.status === 401) window.dispatchEvent(new Event(UNAUTHENTICATED_EVENT));
      throw new ApiError(message, res.status, code);
    }
    return (await res.json()) as T;
  } catch (e) {
    if (e instanceof DOMException && e.name === "AbortError") throw new ApiError(t("app.timeout"), 0, "timeout");
    if (e instanceof TypeError) throw new ApiError(t("app.network"), 0, "network");
    throw e;
  } finally {
    clearTimeout(timer);
  }
}

export const admin = {
  session: () => call<AdminUser>("GET", "/api/v2/session"),
  login: (username: string, password: string) => call<{ user: AdminUser }>("POST", "/api/v2/session/login", { username, password }),
  logout: () => call<{ logged_out: boolean }>("POST", "/api/v2/session/logout"),
  password: (current_password: string, new_password: string) => call("POST", "/api/v2/session/password", { current_password, new_password }),
  metrics: () => call<PlatformMetrics>("GET", "/api/v2/admin/metrics"),
  users: () => call<{ items: IamUser[] }>("GET", "/api/v2/admin/users"),
  createUser: (u: { username: string; display_name: string; role: string; password: string }) => call<IamUser>("POST", "/api/v2/admin/users", u),
  updateUser: (id: string, patch: Record<string, unknown>) => call<IamUser>("PATCH", `/api/v2/admin/users/${id}`, patch),
  audit: (limit = 200, before?: number) => call<{ items: AuditEvent[] }>("GET", `/api/v2/admin/audit?limit=${limit}${before ? `&before=${before}` : ""}`),
  events: () => call<{ events: DashboardEvent[] }>("GET", "/api/v2/admin/events?limit=300"),
  settings: () => call<AdminSettings>("GET", "/api/v2/admin/settings"),
  // «Motor de IA» (real inference on CPU can take minutes: long timeouts)
  storageSettings: () => call<StorageSettings>("GET", "/api/v2/admin/storage"),
  saveStorageSettings: (s: StorageSettingsInput) => call<StorageSettings>("PUT", "/api/v2/admin/storage", s),
  aiConfig: () => call<LlmConfigResponse>("GET", "/api/v2/admin/ai/config"),
  aiHistory: () => call<LlmHistory>("GET", "/api/v2/admin/ai/history?limit=15"),
  aiModels: (c: LlmCandidate) => call<{ listable: boolean; models: string[]; status?: string; message?: string }>("POST", "/api/v2/admin/ai/models", c, 70000),
  aiTest: (c: LlmCandidate) => call<LlmTest>("POST", "/api/v2/admin/ai/test", c, 1250000),
  aiActivate: (c: LlmCandidate, confirm_external: boolean) =>
    call<{ activated: boolean; result: LlmTest; active: LlmConfigView; message: string }>("POST", "/api/v2/admin/ai/activate", { ...c, confirm_external }, 1250000),
  aiRollback: () => call<{ restored: boolean; result: LlmTest; active: LlmConfigView; message: string }>("POST", "/api/v2/admin/ai/rollback", undefined, 1250000),
};
