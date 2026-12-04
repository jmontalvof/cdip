// Same-origin client for the M02 backend. The browser never talks to any other service.
import { t } from "./i18n";
import type { PortalStatus } from "./types";

const TIMEOUT_MS = 8000;

// crypto.randomUUID() exists only in secure contexts; getRandomValues works everywhere (lesson from M01).
export function correlationId(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return `ui-${Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("")}`;
}

async function getJson<T>(path: string): Promise<T> {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), TIMEOUT_MS);
  try {
    const res = await fetch(path, { headers: { "X-Correlation-ID": correlationId(), Accept: "application/json" }, signal: ctrl.signal });
    if (!res.ok) throw new Error(t("error.http", { status: res.status }));
    return (await res.json()) as T;
  } catch (e) {
    if (e instanceof DOMException && e.name === "AbortError") throw new Error(t("error.timeout"));
    if (e instanceof TypeError) throw new Error(t("error.network"));
    throw e;
  } finally {
    clearTimeout(timer);
  }
}

export const api = {
  portal: () => getJson<PortalStatus>("/api/v1/portal"),
};
