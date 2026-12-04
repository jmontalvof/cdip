// End-user portal rendering: Spanish only, honest availability, no internal components, no input surface.
import { describe, expect, it } from "vitest";
import { renderToString } from "react-dom/server";
import { Nav, TopBar } from "./components/Shell";
import { ConversationView, SectionView, SidePanel } from "./components/Views";
import type { FeatureKey, PortalStatus } from "./types";

const KEYS: FeatureKey[] = ["new_conversation", "conversation_history", "query", "attach_pdf", "my_documents", "document_library",
  "document_viewer", "processing_progress", "search", "compare_documents", "research", "references", "my_reports"];

function portal(status: "NOT_AVAILABLE" | "UNKNOWN" | "AVAILABLE", reason: string | null): PortalStatus {
  return {
    platform: { name: "Cognitive Document Intelligence Platform", acronym: "CDIP" }, generated_at: "2026-12-03T10:00:00Z",
    correlation_id: "ui-x", availability_checked: status !== "UNKNOWN",
    features: KEYS.map((key) => ({ key, status, available: status === "AVAILABLE", reason })) as PortalStatus["features"],
    summary: { available: status === "AVAILABLE" ? 13 : 0, total: 13 },
    security: { uploads_allowed: false, agent_execution_allowed: false },
  };
}

function renderAll(p: PortalStatus | null): string {
  return [
    renderToString(<TopBar status={p} error={null} theme="tech" onTheme={() => {}} onToggleNav={() => {}} />),
    renderToString(<Nav current="new_conversation" status={p} open onNavigate={() => {}} />),
    renderToString(<ConversationView status={p} />),
    ...KEYS.filter((k) => k !== "new_conversation").map((k) => renderToString(<SectionView featureKey={k} status={p} />)),
    renderToString(<SidePanel status={p} />),
  ].join("\n");
}

const visible = (html: string) => html.replace(/<!-- -->/g, "").replace(/<[^>]+>/g, " ").replace(/&[a-z]+;|&#\d+;/g, " ")
  .replace(/\s+/g, " ").replace("Cognitive Document Intelligence Platform", " ");

const INTERNAL = /\bM\d{2}\b|núcleo|módulo|catálogo|contrato|servicio cdip|cdip-|Harness|Guardrails|salvaguardas|IAM|M00|API|registr/i;
const ENGLISH = /\b(New|Conversation|History|Documents|Library|Viewer|Search|Compare|Research|Reports|Send|Attach|Upload|Loading|available|unavailable|NOT_AVAILABLE|UNKNOWN|AVAILABLE|service_pending|integration_pending|security_restricted|platform_unreachable)\b/;

describe("portal with every function not available (current platform)", () => {
  const html = renderAll(portal("NOT_AVAILABLE", "service_pending"));
  const text = visible(html);

  it("shows the 13 functions with their Spanish names", () => {
    for (const s of ["Nueva conversación", "Historial de conversaciones", "Mis documentos", "Adjuntar PDF", "Buscar información",
      "Comparar documentos", "Investigar", "Mis informes", "Biblioteca documental", "Visor de documentos", "Referencias y fuentes",
      "Progreso de procesamiento", "Escribe tu consulta en lenguaje natural", "Azul tecnológico", "Cognitive Document"]) {
      expect(html, s).toContain(s);
    }
  });
  it("is Spanish and does not reveal internal components", () => {
    expect(text.match(ENGLISH)?.[0] ?? null).toBeNull();
    expect(text.match(INTERNAL)?.[0] ?? null).toBeNull();
  });
  it("never simulates: query, attach and send are disabled and no input surface exists", () => {
    expect(html).toMatch(/<textarea[^>]*disabled=""/);
    expect(html).toMatch(/data-testid="attach-pdf"[^>]*disabled=""|disabled=""[^>]*data-testid="attach-pdf"/);
    expect(html).toMatch(/data-testid="send"[^>]*disabled=""|disabled=""[^>]*data-testid="send"/);
    expect(html).not.toMatch(/<form|<input/);
    expect(text).toContain("No disponible todavía");
    expect(text).toContain("se activará cuando el servicio que la proporciona esté en funcionamiento");
  });
});

describe("portal when availability cannot be checked", () => {
  const text = visible(renderAll(null));
  it("says so honestly, without assuming anything", () => {
    expect(text).toContain("Sin comprobar");
    expect(text).toContain("Comprobando disponibilidad");
    expect(text.match(INTERNAL)?.[0] ?? null).toBeNull();
  });
});

describe("portal when a function becomes really available (future)", () => {
  const html = renderAll(portal("AVAILABLE", null));
  it("enables the controls only then", () => {
    expect(html).not.toMatch(/<textarea[^>]*disabled=""/);
    expect(html).toContain("13 de 13 funciones disponibles");
  });
});
