import { describe, expect, it } from "vitest";
import dictionary from "../../i18n/es-ES.json";
import { DEFAULT_ROUTE, NAV_GROUPS, ROUTES, THEMES, featureOf, hashFor, normalizeTheme, routeFromHash } from "./logic";
import { correlationId } from "./api";
import { LOCALE, featureText, reasonText, statusLabel, t } from "./i18n";
import type { FeatureKey } from "./types";

const KEYS: FeatureKey[] = ["new_conversation", "conversation_history", "query", "attach_pdf", "my_documents", "document_library",
  "document_viewer", "processing_progress", "search", "compare_documents", "research", "references", "my_reports"];

describe("routes and navigation", () => {
  it("maps Spanish slugs to features and falls back to a new conversation", () => {
    expect(routeFromHash("#/buscar")).toBe("search");
    expect(routeFromHash("#/informes")).toBe("my_reports");
    expect(routeFromHash("#/../../etc")).toBe(DEFAULT_ROUTE);
    expect(routeFromHash("")).toBe("new_conversation");
    for (const slug of Object.keys(ROUTES)) expect(hashFor(ROUTES[slug])).toBe(`#/${slug}`);
  });
  it("navigation offers user tasks only, every page feature once", () => {
    const items = ["new_conversation", ...NAV_GROUPS.flatMap((g) => g.items)];
    expect(new Set(items).size).toBe(items.length);
    expect(items.sort()).toEqual(Object.values(ROUTES).sort());
    expect(NAV_GROUPS.map((g) => g.title)).toEqual(["Conversaciones", "Documentos", "Análisis", "Informes"]);
  });
});

describe("themes", () => {
  it("offers light, dark and tech-blue in Spanish", () => {
    expect(THEMES.map((th) => th.id)).toEqual(["light", "dark", "tech"]);
    expect(THEMES.map((th) => th.label)).toEqual(["Claro", "Oscuro", "Azul tecnológico"]);
    expect(normalizeTheme("neon")).toBe("tech");
  });
});

describe("availability is never assumed", () => {
  it("an unreported feature is unknown and not available", () => {
    expect(featureOf(null, "search")).toEqual({ key: "search", status: "UNKNOWN", available: false, reason: "platform_unreachable" });
  });
  it("correlation IDs do not need a secure context and carry no module ID", () => {
    expect(correlationId()).toMatch(/^ui-[0-9a-f]{32}$/);
  });
});

describe("es-ES dictionary", () => {
  it("covers the 13 functions, statuses and reasons", () => {
    expect(LOCALE).toBe("es-ES");
    expect(Object.keys(dictionary.features).sort()).toEqual([...KEYS].sort());
    for (const k of KEYS) expect(featureText(k).title.length).toBeGreaterThan(3);
    expect(featureText("attach_pdf").title).toBe("Adjuntar PDF");
    expect(statusLabel("NOT_AVAILABLE")).toBe("No disponible todavía");
    expect(reasonText("security_restricted")).toContain("seguridad");
    expect(reasonText(null)).toBe("");
    expect(t("status.summary", { available: 0, total: 13 })).toBe("0 de 13 funciones disponibles");
  });
});
