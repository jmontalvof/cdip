import { describe, expect, it } from "vitest";
import { renderToString } from "react-dom/server";
import { ModuleGraph } from "./components/ModuleGraph";
import { IndicatorCards, Sidebar, TopBar, AssistantDrawer } from "./components/Panels";
import type { Indicator, ModuleView } from "./types";

const modules: ModuleView[] = Array.from({ length: 17 }, (_, i) => ({
  id: `M${String(i).padStart(2, "0")}`, name: `Módulo ${i}`, slug: `m${i}`,
  catalog_status: i < 2 ? "implemented" : "planned", registered: i < 2, state: i < 2 ? "running" : null,
  health: i < 2 ? "ok" : null, visual_status: i < 2 ? "HEALTHY" : "NOT_IMPLEMENTED", detail: "",
}));

describe("ModuleGraph", () => {
  const html = renderToString(<ModuleGraph modules={modules} onSelect={() => {}} />);
  it("renders exactly 17 circular nodes and M00 only once", () => {
    expect(html.match(/data-node="/g)).toHaveLength(17);
    expect(html.match(/data-node="M00"/g)).toHaveLength(1);
    expect(html.match(/class="node-circle"/g)).toHaveLength(17);
  });
  it("encodes each node status", () => {
    expect(html.match(/data-status="HEALTHY"/g)).toHaveLength(2);
    expect(html.match(/data-status="NOT_IMPLEMENTED"/g)).toHaveLength(15);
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
    expect(card).toContain("NOT_IMPLEMENTED");
    expect(card).not.toMatch(/indicator-value-/);
    expect(card).not.toMatch(/>\s*\d+\s*</);
  });
  it("shows real values when available", () => {
    expect(html).toContain('data-testid="indicator-value-contracts_registered"');
    expect(html).toContain(">25<");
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
    expect(html).toContain("M02 · NOT_IMPLEMENTED");
  });
  it("lists the 17 catalog modules in the sidebar", () => {
    const html = renderToString(<Sidebar modules={modules} open current="dashboard" onNavigate={() => {}} />);
    expect(html.match(/data-testid="nav-M\d\d"/g)).toHaveLength(17);
  });
  it("assistant placeholder offers no document input", () => {
    const html = renderToString(<AssistantDrawer open onClose={() => {}} safetyMode="fail_closed" />);
    expect(html).not.toMatch(/<input|<textarea|<form/);
    expect(html).toContain("FAIL_CLOSED");
  });
});
