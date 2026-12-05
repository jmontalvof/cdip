import { describe, expect, it } from "vitest";
import {
  MENU, authorLabel, b64urlJson, citationHash, conversationTitle, formatBytes, mergeLineRects, moveItem, normalizeTheme,
  parseBbox, parseRanges, parseRoute, pathToHash, processingLabel, processingPercent, reportMarkdown, routeHash, splitCitations,
} from "./logic";
import type { Processing } from "./types";

const ID = "01a242ef-8121-7c2b-8547-77e3269477ad";

describe("routes", () => {
  it("has exactly the 10 menu entries of the portal, in order", () => {
    expect(MENU.map((m) => m.view)).toEqual(["chat", "historial", "documentos", "cargar", "visor", "editor", "versiones",
      "comparar", "informes", "configuracion"]);
  });
  it("parses and builds hashes", () => {
    expect(parseRoute(`#/visor/${ID}?v=2&p=3`)).toEqual({ view: "visor", id: ID, params: { v: "2", p: "3" } });
    expect(parseRoute("#/nada")).toEqual({ view: "chat", id: null, params: {} });
    expect(parseRoute("#/visor/../../etc")).toEqual({ view: "chat", id: null, params: {} });
    expect(routeHash("comparar", null, { a: "x", b: undefined })).toBe("#/comparar?a=x");
  });
  it("turns assistant citations and shared links into the viewer route", () => {
    expect(citationHash({ document_id: ID, version: 2, page: 3, bbox: [72, 90.04, 520, 180], href: `/documentos/${ID}?version=2&pagina=3` }))
      .toBe(`#/visor/${ID}?v=2&p=3&b=72%2C90%2C520%2C180`);
    expect(citationHash({ document_id: "javascript:alert(1)", version: 1, page: 1 })).toBe("#/documentos");
    expect(pathToHash(`/documentos/${ID}`, "?version=4&pagina=9")).toBe(`#/visor/${ID}?v=4&p=9`);
    expect(pathToHash("/otra", "")).toBeNull();
    expect(parseBbox("1,2,3,4")).toEqual([1, 2, 3, 4]);
    expect(parseBbox("1,2,x,4")).toBeNull();
  });
});

describe("formatting and encoding", () => {
  it("formats sizes in Spanish", () => {
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(1536)).toBe("1,5 KB");
    expect(formatBytes(null)).toBe("—");
  });
  it("encodes metadata headers as base64url UTF-8 JSON", () => {
    const enc = b64urlJson({ title: "Año fiscal ñ €" });
    expect(enc).not.toMatch(/[+/=]/);
    const json = new TextDecoder().decode(Uint8Array.from(atob(enc.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0)));
    expect(JSON.parse(json)).toEqual({ title: "Año fiscal ñ €" });
  });
  it("never shows internal subjects as authors", () => {
    expect(authorLabel("user:0b5c3a1d-aaaa")).toBe("Usuario 0b5c3a1d");
    expect(authorLabel("service:m03")).toBe("Plataforma");
    expect(authorLabel(null)).toBe("—");
  });
  it("normalises themes", () => {
    expect(normalizeTheme("dark")).toBe("dark");
    expect(normalizeTheme("hacker")).toBe("light");
  });
});

describe("processing status", () => {
  const p = (status: Processing["status"], ex = 0, ix = 0): Processing => ({ document_id: ID, version: 1, status,
    stages: { extraction: { status: "processing", progress: ex }, index: { status: "indexing", progress: ix } }, searchable_version: null });
  it("labels and percentages", () => {
    expect(processingLabel(p("ready")).key).toBe("processing.ready");
    expect(processingLabel(null).tone).toBe("unknown");
    expect(processingPercent(p("processing", 50, 0))).toBe(25);
    expect(processingPercent(p("indexing", 100, 100))).toBe(99);
    expect(processingPercent(p("ready"))).toBe(100);
  });
});

describe("editor helpers", () => {
  it("parses page ranges strictly", () => {
    expect(parseRanges("1-3, 5", 6)).toEqual([[1, 3], [5, 5]]);
    expect(parseRanges("4-2", 6)).toBeNull();
    expect(parseRanges("1-9", 6)).toBeNull();
    expect(parseRanges("a", 6)).toBeNull();
  });
  it("moves pages", () => {
    expect(moveItem([1, 2, 3], 1, -1)).toEqual([2, 1, 3]);
    expect(moveItem([1, 2, 3], 0, -1)).toEqual([1, 2, 3]);
  });
  it("merges selection rectangles of one line", () => {
    expect(mergeLineRects([[10, 100, 50, 112], [50.5, 100, 90, 112], [10, 80, 40, 92]])).toEqual([[10, 100, 90, 112], [10, 80, 40, 92]]);
  });
});

describe("answers", () => {
  it("only links citations that exist", () => {
    expect(splitCitations("Diez años [1] y [7].", new Set([1]))).toEqual([
      { kind: "text", text: "Diez años " }, { kind: "cite", n: 1 }, { kind: "text", text: " y [7]." }]);
  });
  it("builds titles and markdown reports", () => {
    expect(conversationTitle("  hola   mundo ")).toBe("hola mundo");
    expect(conversationTitle("x".repeat(100)).length).toBe(78);
    const md = reportMarkdown("Informe: A", "Texto [1].", [{ n: 1, document_id: ID, title: "Normativa", version: 2, page: 3 }], new Date(0));
    expect(md).toContain("# Informe: A");
    expect(md).toContain("1. Normativa — versión 2, pág. 3");
  });
});

describe("model labels", () => {
  it("hide technical model names", async () => {
    const { modelLabel } = await import("./logic");
    expect(modelLabel("Preciso (Qwen2.5 7B)")).toBe("Preciso");
    expect(modelLabel("Rápido (Qwen2.5 1.5B)")).toBe("Rápido");
  });
});
