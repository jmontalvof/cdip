// ADR-018: everything a user can read in M01 is Spanish (es-ES). Technical values stay only in attributes
// (data-*, title) for tests and operators. The fixture mimics M00: English catalog names and technical values.
import { describe, expect, it } from "vitest";
import { renderToString } from "react-dom/server";
import { ModuleGraph } from "./components/ModuleGraph";
import { AssistantDrawer, EventsPanel, IndicatorCards, Sidebar, StatusPanel, TopBar } from "./components/Panels";
import type { DashboardEvent, ModuleView, Overview } from "./types";

const CATALOG = ["Core", "Dashboard", "Cognitive Assistant", "Document Repository", "Document Intelligence", "Vector Engine",
  "Semantic Search", "Cognitive RAG", "Knowledge Graph", "Agent Harness", "Guardrails Engine", "LLM Gateway",
  "Agent Monitor & Observability", "AI Evals", "Security & IAM", "Reports", "PDF Viewer"];

const modules: ModuleView[] = CATALOG.map((name, i) => ({
  id: `M${String(i).padStart(2, "0")}`, name, slug: name.toLowerCase(), catalog_status: i < 2 ? "implemented" : "planned",
  registered: i < 2, state: i < 2 ? "running" : null, health: i < 2 ? "ok" : null,
  visual_status: i < 2 ? "HEALTHY" : "NOT_IMPLEMENTED", detail: i < 2 ? "operativo" : "pendiente de implementación",
}));

const overview = {
  platform: { name: "Cognitive Document Intelligence Platform", acronym: "CDIP" },
  generated_at: "2026-12-03T10:00:00Z", correlation_id: "x",
  core: { reachable: true, status: "ok", latency_ms: 3.4, error: null },
  registration: { status: "registered", detail: "registrado" },
  modules,
  indicators: [
    { key: "guardrails", label: "Salvaguardas", category: "seguridad", provider_module: "M10", status: "AVAILABLE", value: "FAIL_CLOSED", unit: null, source: "M00" },
    { key: "services_status", label: "Estado de los servicios", category: "servicios", provider_module: "M00", status: "AVAILABLE", value: "OK", unit: null, source: "M00" },
    { key: "ai_evals", label: "Evaluación de IA", category: "cognitivo", provider_module: "M13", status: "NOT_IMPLEMENTED", value: null, unit: null, source: "M13" },
    { key: "x", label: "Indicador", category: "recursos", provider_module: "M01", status: "UNAVAILABLE", value: null, unit: null, source: "s" },
  ],
  safety: { mode: "fail_closed", agent_execution_allowed: false, default_policy_decision: "deny", retrieved_content_trust: "untrusted", providers: {} },
  services: { overall: "ok", registered: 2, probed: 2, not_deployed: 15, by_status: {} },
  resources: { self: { memory_bytes: 44040192, memory_limit_bytes: 201326592, cpu_percent: 0.5, pids: 23, source: "cgroup" },
               platform: { status: "NOT_IMPLEMENTED", detail: "Monitorización y observabilidad (M12) no implementado" } },
  refresh: { min_s: 1, max_s: 10, default_s: 5 },
} as unknown as Overview;

const events: DashboardEvent[] = [
  { event_id: "1", at: "2026-12-03T10:00:00Z", type: "core.reachable", module_id: "M00", severity: "info", message: "El núcleo (M00) vuelve a estar accesible", source: "M01" },
  { event_id: "2", at: "2026-12-03T10:00:01Z", type: "module.lifecycle", module_id: "M01", severity: "info", message: "Panel administrativo (M01): Arrancando → En ejecución (salud correcta)", source: "M00" },
];

/** Visible text only: tags (and therefore attributes such as data-* and title) removed; official name allowed. */
function visibleText(html: string): string {
  return html.replace(/<!-- -->/g, "").replace(/<[^>]+>/g, " ").replace(/&[a-z]+;|&#\d+;/g, " ")
    .replace(/\s+/g, " ").replace("Cognitive Document Intelligence Platform", " ");
}

const ENGLISH = /\b(Core|Dashboard|Assistant|Repository|Intelligence|Engine|Search|Harness|Guardrails|Gateway|Monitor|Observability|Evals|Security|Reports|Viewer|HEALTHY|NOT_IMPLEMENTED|UNAVAILABLE|AVAILABLE|FAIL_CLOSED|fail_closed|running|starting|registered|planned|implemented|healthy|unknown|deny|untrusted|ok|OK|Loading|Error loading)\b/;

describe("M01 visible text is Spanish (es-ES)", () => {
  const html = [
    renderToString(<TopBar overview={overview} theme="tech" onTheme={() => {}} refresh={5} onRefresh={() => {}} paused={false}
      onPause={() => {}} lastUpdate="2026-12-03T10:00:00Z" error={null} onToggleSidebar={() => {}} onAssistant={() => {}} />),
    renderToString(<Sidebar modules={modules} open current="dashboard" onNavigate={() => {}} />),
    renderToString(<IndicatorCards indicators={overview.indicators} />),
    renderToString(<ModuleGraph modules={modules} onSelect={() => {}} />),
    renderToString(<StatusPanel overview={overview} />),
    renderToString(<EventsPanel events={events} modules={modules} open onToggle={() => {}} />),
    renderToString(<AssistantDrawer open onClose={() => {}} safetyMode="fail_closed" assistantStatus="NOT_IMPLEMENTED" />),
  ].join("\n");
  const text = visibleText(html);

  it("contains no English terms in visible text", () => {
    expect(text.match(ENGLISH)?.[0] ?? null).toBeNull();
  });

  it("shows Spanish module names, states and values", () => {
    for (const s of ["Núcleo", "Panel administrativo", "Asistente cognitivo", "Motor de salvaguardas", "Visor de PDF",
      "Operativo", "No implementado", "Bloqueo preventivo", "Denegar", "No confiable", "En ejecución", "Correcta",
      "Planificado", "Núcleo accesible", "Ciclo de vida", "No disponible"]) {
      expect(text, s).toContain(s);
    }
  });

  it("keeps technical values in attributes for operators and tests", () => {
    expect(html).toContain('data-status="NOT_IMPLEMENTED"');
    expect(html).toContain('data-value="fail_closed"');
    expect(html).toContain('title="FAIL_CLOSED"');
    expect(html).toContain('data-type="module.lifecycle"');
  });

  it("uses es-ES number formatting", () => {
    expect(text).toContain("42 MiB / 192 MiB");
    expect(text).toContain("0,5 %");
    expect(text).toContain("3,4 ms");
  });
});
