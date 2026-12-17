// Administration panel (CR-0007, phase H): admin login, 9-entry menu, routes and honest "not available" states.
import { toForm, toSettings } from "./components/FileSettings";
import { describe, expect, it } from "vitest";
import { renderToString } from "react-dom/server";
import { ADMIN_MENU, AdminLogin, AdminMenu, MonitoringView, StorageView, bytes, duration } from "./components/Admin";
import { routeFromHash } from "./logic";
import type { PlatformMetrics } from "./types";

const visible = (html: string) => html.replace(/<!-- -->/g, "").replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");

describe("administration", () => {
  it("has the 9 menu entries of the directive, in Spanish", () => {
    const text = visible(renderToString(<AdminMenu current="" open onNavigate={() => {}} overview={null} />));
    for (const l of ["Panel principal", "Estado de servicios", "Almacenamiento", "Procesamiento PDF", "Motor de IA", "Usuarios y permisos",
      "Monitorización", "Logs y auditoría", "Configuración"]) expect(text).toContain(l);
    expect(ADMIN_MENU).toHaveLength(9);
  });
  it("routes", () => {
    expect(routeFromHash("#/usuarios")).toEqual({ view: "usuarios" });
    expect(routeFromHash("#/module/M03")).toEqual({ view: "module", id: "M03" });
    expect(routeFromHash("#/hack")).toEqual({ view: "dashboard" });
  });
  it("login is for administrators and Spanish", () => {
    const text = visible(renderToString(<AdminLogin onLogin={() => {}} />));
    expect(text).toContain("Acceso exclusivo para administradores");
    expect(text).not.toMatch(/\b(Login|Password|Username)\b/);
  });
  it("a source that does not answer is reported, never estimated", () => {
    const m: PlatformMetrics = { generated_at: "2026-12-05T10:00:00Z", processes: {}, self: null,
      host: { load: null, cpus: 16, cpu_percent: null, memory: null, uptime_s: null, disk: null },
      stats: { M03: { status: "unavailable", data: null, error: "ConnectError" } } };
    const html = renderToString(<StorageView metrics={m} />);
    expect(html).toContain('data-status="unavailable"');
    expect(visible(html)).toContain("La fuente no responde");
    expect(visible(renderToString(<MonitoringView metrics={m} overview={null} />))).toContain("midiendo");
  });
  it("formats sizes and durations", () => {
    expect(bytes(1536)).toBe("1,5 KB");
    expect(duration(3700)).toBe("1 h 1 min");
  });
});

describe("file settings (CR-0009)", () => {
  const current = { max_file_bytes: null, storage_quota_bytes: 21474836480, user_quota_bytes: null, min_free_bytes: 1000000,
    upload_chunk_bytes: 8388608, upload_session_ttl_h: 24, max_parallel_uploads: 4, enabled_formats: ["pdf"],
    zip_max_ratio: 200, zip_max_entries: 100000 };
  it("keeps untouched values exact, treats empty as no limit and rejects invalid numbers", () => {
    const form = toForm(current);
    expect(form.max_file_bytes).toBe("");
    expect(toSettings(current, form, ["pdf"])).toEqual(current);
    expect(toSettings(current, { ...form, max_file_bytes: "500" }, ["pdf", "csv"]))
      .toEqual({ ...current, max_file_bytes: 524288000, enabled_formats: ["pdf", "csv"] });
    expect(toSettings(current, { ...form, storage_quota_bytes: "" }, ["pdf"])).toBeNull();
    expect(toSettings(current, { ...form, zip_max_ratio: "mucho" }, ["pdf"])).toBeNull();
  });
});
