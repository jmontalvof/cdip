// Administration panel (CR-0007, phase H): admin login, 9-entry menu, routes and honest "not available" states.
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
