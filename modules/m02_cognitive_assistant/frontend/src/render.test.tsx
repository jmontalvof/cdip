// Portal rendering: Spanish only, the 10 menu entries, no internal components, no tokens in the page.
import { describe, expect, it } from "vitest";
import { renderToString } from "react-dom/server";
import { Login } from "./components/Login";
import { Sidebar, TopBar } from "./components/Shell";
import dictionary from "../../i18n/es-ES.json";
import type { PortalStatus } from "./types";

const visible = (html: string) => html.replace(/<!-- -->/g, "").replace(/<[^>]+>/g, " ").replace(/&[a-z]+;|&#\d+;/g, " ")
  .replace(/\s+/g, " ").replace("Cognitive Document Intelligence Platform", " ");
const INTERNAL = /\bM\d{2}\b|núcleo|módulo|catálogo|contrato|cdip-|Harness|Guardrails|IAM|API|pgvector|Ollama|qwen|bge|pikepdf|pdfium/i;
const ENGLISH = /\b(New|Conversation|History|Documents|Upload|Viewer|Compare|Reports|Settings|Send|Login|Password|Loading)\b/;

const status = (available: boolean): PortalStatus => ({
  platform: { name: "Cognitive Document Intelligence Platform", acronym: "CDIP" }, generated_at: "2026-12-05T10:00:00Z",
  correlation_id: "ui-x", availability_checked: true,
  features: ["new_conversation", "conversation_history", "query", "attach_pdf", "my_documents", "document_library", "document_viewer",
    "processing_progress", "search", "compare_documents", "research", "references", "my_reports"]
    .map((key) => ({ key, status: available ? "AVAILABLE" : "NOT_AVAILABLE", available, reason: available ? null : "service_pending" })) as PortalStatus["features"],
  summary: { available: available ? 13 : 0, total: 13 }, security: { uploads_allowed: true, agent_execution_allowed: true },
});

describe("portal shell", () => {
  const html = [
    renderToString(<TopBar user={{ username: "ana", display_name: "Ana Pérez", role: "USUARIO" }} theme="light" onTheme={() => {}} onToggleNav={() => {}} onLogout={() => {}} />),
    renderToString(<Sidebar current="chat" open status={status(true)} conversations={[{ id: "c1", title: "Plazos", created_at: "", updated_at: "" }]}
                            activeConversation={null} onNavigate={() => {}} />),
  ].join("\n");
  const text = visible(html);
  it("shows the 10 menu entries in Spanish", () => {
    for (const label of ["Nueva conversación", "Historial", "Mis documentos", "Cargar PDF", "Visor PDF", "Editor PDF", "Versiones",
      "Comparar documentos", "Informes", "Configuración"]) expect(text).toContain(label);
    expect((html.match(/data-testid="nav-[a-z]+"/g) ?? []).filter((x) => !/nav-(recent|conversation)"/.test(x)).length).toBe(10);
  });
  it("never shows internal names or English", () => {
    expect(text).not.toMatch(INTERNAL);
    expect(text).not.toMatch(ENGLISH);
    expect(text).toContain("Ana Pérez");
  });
  it("marks unavailable functions honestly", () => {
    const down = renderToString(<Sidebar current="chat" open status={status(false)} conversations={[]} activeConversation={null} onNavigate={() => {}} />);
    expect(down).toContain('data-available="false"');
    expect(visible(down)).toContain("No disponible");
  });
});

describe("login", () => {
  it("is Spanish and has no secrets", () => {
    const text = visible(renderToString(<Login onLogin={() => {}} />));
    expect(text).toContain("Iniciar sesión");
    expect(text).toContain("Contraseña");
    expect(text).not.toMatch(INTERNAL);
  });
});

describe("dictionary", () => {
  it("is Spanish and free of internal names", () => {
    for (const [k, v] of Object.entries(dictionary.ui)) {
      expect(v, k).not.toMatch(INTERNAL);
      expect(v.trim(), k).not.toBe("");
    }
  });
});
