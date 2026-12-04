// Same-origin client for the M01 backend. The browser never talks to M00 directly.
import { t } from "./i18n";
import type { DashboardEvent, ModuleDetailResponse, Overview } from "./types";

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
