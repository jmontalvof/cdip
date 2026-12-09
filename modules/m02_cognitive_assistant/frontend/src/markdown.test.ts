import { describe, expect, it } from "vitest";
import { parseInline, parseMarkdown } from "./markdown";

describe("safe markdown: inline", () => {
  it("parses strong, emphasis, code and only real citations", () => {
    expect(parseInline("Se conservan **seis años** [1], *no* [7] y `x<y`.", new Set([1]))).toEqual([
      { t: "text", v: "Se conservan " }, { t: "strong", c: [{ t: "text", v: "seis años" }] }, { t: "text", v: " " },
      { t: "cite", n: 1 }, { t: "text", v: ", " }, { t: "em", c: [{ t: "text", v: "no" }] }, { t: "text", v: " [7] y " },
      { t: "code", v: "x<y" }, { t: "text", v: "." }]);
  });
  it("keeps citations inside bold text", () => {
    expect(parseInline("**Facturas [2]**", new Set([2]))).toEqual([{ t: "strong", c: [{ t: "text", v: "Facturas " }, { t: "cite", n: 2 }] }]);
  });
  it("reduces links to their text and never produces URLs", () => {
    expect(parseInline("ver [aquí](javascript:alert(1)) y [web](https://ejemplo.org)")).toEqual([
      { t: "text", v: "ver aquí y web" }]);
  });
  it("leaves raw HTML and unbalanced markers as literal text", () => {
    const xss = '<img src=x onerror="alert(1)"> <script>alert(2)</script> **sin cerrar';
    expect(parseInline(xss)).toEqual([{ t: "text", v: xss }]);
  });
  it("does not treat snake_case or arithmetic as emphasis", () => {
    expect(parseInline("valor_total_neto y 2 * 3 * 4")).toEqual([{ t: "text", v: "valor_total_neto y 2 * 3 * 4" }]);
  });
});

describe("safe markdown: blocks", () => {
  it("renders the real answer shape of the local model (bold headers + bullet list with citations)", () => {
    const answer = "**Síntesis:** El documento establece políticas.\n\n**Puntos clave:**\n\n- [1] **Contratos firmados:** diez años.\n  \n" +
      "- [2] **Facturas emitidas:** seis años.\n  \n- [3] **Soportes en papel:** trituradora.";
    const b = parseMarkdown(answer, new Set([1, 2, 3]));
    expect(b.map((x) => x.t)).toEqual(["p", "p", "list"]);
    const list = b[2] as Extract<typeof b[number], { t: "list" }>;
    expect(list.ordered).toBe(false);
    expect(list.items).toHaveLength(3);
    expect(list.items[1]).toEqual([{ t: "p", c: [{ t: "cite", n: 2 }, { t: "text", v: " " },
      { t: "strong", c: [{ t: "text", v: "Facturas emitidas:" }] }, { t: "text", v: " seis años." }] }]);
  });
  it("parses headings, ordered and nested lists, quotes, code, rules and tables", () => {
    const md = "## Resumen\n\n1. Uno\n2. Dos\n   - a\n   - b\n\n> cita\n\n```\n<b>no html</b>\n```\n\n---\n\n| Plazo | Años |\n|---|---:|\n| Facturas | 6 |";
    const b = parseMarkdown(md);
    expect(b.map((x) => x.t)).toEqual(["h", "list", "quote", "code", "hr", "table"]);
    const ol = b[1] as Extract<typeof b[number], { t: "list" }>;
    expect(ol.ordered && ol.start === 1 && ol.items.length === 2).toBe(true);
    expect(ol.items[1].map((x) => x.t)).toEqual(["p", "list"]);
    expect(b[3]).toEqual({ t: "code", v: "<b>no html</b>" });
    expect(b[5]).toEqual({ t: "table", head: [[{ t: "text", v: "Plazo" }], [{ t: "text", v: "Años" }]],
      rows: [[[{ t: "text", v: "Facturas" }], [{ t: "text", v: "6" }]]] });
  });
  it("is tolerant with partial text while streaming", () => {
    expect(() => parseMarkdown("**Resumen\n- uno\n```\ncódigo sin cerrar")).not.toThrow();
    expect(parseMarkdown("")).toEqual([]);
  });
  it("keeps paragraphs and their line breaks", () => {
    expect(parseMarkdown("línea 1\nlínea 2\n\nNota: x")).toEqual([
      { t: "p", c: [{ t: "text", v: "línea 1\nlínea 2" }] }, { t: "p", c: [{ t: "text", v: "Nota: x" }] }]);
  });
});
