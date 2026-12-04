import { describe, expect, it } from "vitest";
import { renderToString } from "react-dom/server";
import { ModuleGraph } from "./components/ModuleGraph";
import { IndicatorCards, Sidebar, TopBar, AssistantDrawer } from "./components/Panels";
import type { Indicator, ModuleView, Overview } from "./types";

const IDS = ["M00", "M01", "M02", "M03", "M04", "M05", "M07", "M14"]; // CR-0007
const modules: ModuleView[] = IDS.map((id, i) => ({
  id, name: `Módulo ${i}`, slug: `m${i}`,
  catalog_status: i < 2 ? "implemented" : "planned", registered: i < 2, state: i < 2 ? "running" : null,
  health: i < 2 ? "ok" : null, visual_status: i < 2 ? "HEALTHY" : "NOT_IMPLEMENTED", detail: "",
}));

describe("ModuleGraph", () => {
  const html = renderToString(<ModuleGraph modules={modules} onSelect={() => {}} />);
  it("renders one circular node per module and M00 only once", () => {
    expect(html.match(/data-node="/g)).toHaveLength(8);
    expect(html.match(/data-node="M00"/g)).toHaveLength(1);
    expect(html.match(/class="node-circle"/g)).toHaveLength(8);
  });
  it("encodes each node status", () => {
    expect(html.match(/data-status="HEALTHY"/g)).toHaveLength(2);
    expect(html.match(/data-status="NOT_IMPLEMENTED"/g)).toHaveLength(6);
  });
  it("offers zoom and fullscreen controls", () => {
    for (const id of ["zoom-in", "zoom-out", "zoom-reset", "fullscreen"]) expect(html).toContain(`data-testid="${id}"`);
  });
});

describe("IndicatorCards", () => {
  const indicators: Indicator[] = [
    { key: "documents_stored", label: "Documentos almacenados", category: "documental", provider_module: "M03", status: "NOT_IMPLEMENTED", value: null, unit: null, source: "M03" },
    { key: "contracts_registered", label: "Contratos", category: "servicios", provider_module: "M00", status: "AVAILABLE", value: 25, unit: null, source: "M00" },
  ];
  const html = renderToString(<IndicatorCards indicators={indicators} />);
  it("never shows a number for an indicator without a real source", () => {
    const card = html.split('data-testid="indicator-documents_stored"')[1].split("</article>")[0];
    expect(card).toContain('data-status="NOT_IMPLEMENTED"');
    expect(card).toContain(">No implementado<");
    expect(card).not.toMatch(/indicator-value-/);
    expect(card).not.toMatch(/>\s*\d+\s*</);
  });
  it("shows real values when available", () => {
    expect(html).toContain('data-testid="indicator-value-contracts_registered"');
    expect(html).toContain(">25<");
  });
});

describe("assistant access (CR-0003 part B)", () => {
  it("links to the end-user portal only when M02 is operational", () => {
    const ok = renderToString(<AssistantDrawer open onClose={() => {}} safetyMode="fail_closed" assistantStatus="HEALTHY" portalUrl="http://localhost:17002" />);
    expect(ok).toContain('data-testid="assistant-portal-link"');
    expect(ok).toContain('href="http://localhost:17002"');
    expect(ok).toContain('rel="noopener noreferrer"');
    expect(ok).toContain("túnel SSH del puerto 17002");
    expect(ok).not.toMatch(/<iframe|<input|<textarea|<form/);
    const down = renderToString(<AssistantDrawer open onClose={() => {}} safetyMode="fail_closed" assistantStatus="ERROR" portalUrl="http://localhost:17002" />);
    expect(down).not.toContain("assistant-portal-link");
    expect(down).toContain("no está operativo");
    const planned = renderToString(<AssistantDrawer open onClose={() => {}} safetyMode="fail_closed" assistantStatus="NOT_IMPLEMENTED" portalUrl="http://localhost:17002" />);
    expect(planned).not.toContain("assistant-portal-link");
  });
});

describe("shell", () => {
  it("shows the full platform name and acronym", () => {
    const html = renderToString(<TopBar overview={null} theme="tech" onTheme={() => {}} refresh={5} onRefresh={() => {}}
      paused={false} onPause={() => {}} lastUpdate={null} error={null} onToggleSidebar={() => {}} onAssistant={() => {}} />);
    expect(html).toContain("Cognitive Document Intelligence Platform");
    expect(html).toContain(">CDIP<");
    expect(html.match(/<option /g)).toHaveLength(10);
    for (const t of ["light", "dark", "tech"]) expect(html).toContain(`data-testid="theme-${t}"`);
  });
  it("shows the real M02 status on the assistant access, in Spanish", () => {
    const overview = { core: { reachable: true, status: "ok", latency_ms: 3, error: null }, modules } as unknown as Overview;
    const html = renderToString(<TopBar overview={overview} theme="tech" onTheme={() => {}} refresh={5} onRefresh={() => {}}
      paused={false} onPause={() => {}} lastUpdate={null} error={null} onToggleSidebar={() => {}} onAssistant={() => {}} />);
    const button = html.split('data-testid="assistant-open"')[1].split("</button>")[0];
    expect(button).toContain('data-status="NOT_IMPLEMENTED"');
    expect(button).toContain("No implementado");
  });
  it("lists the 8 catalog modules in the sidebar", () => {
    const html = renderToString(<Sidebar modules={modules} open current="dashboard" onNavigate={() => {}} />);
    expect(html.match(/data-testid="nav-M\d\d"/g)).toHaveLength(8);
  });
  it("assistant placeholder offers no document input", () => {
    const html = renderToString(<AssistantDrawer open onClose={() => {}} safetyMode="fail_closed" assistantStatus="NOT_IMPLEMENTED" />);
    expect(html).not.toMatch(/<input|<textarea|<form/);
    expect(html).toContain("Bloqueo preventivo");
    expect(html).toContain('data-status="NOT_IMPLEMENTED"');
  });
});
