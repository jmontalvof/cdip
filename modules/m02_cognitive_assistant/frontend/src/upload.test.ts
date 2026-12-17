import { afterEach, describe, expect, it, vi } from "vitest";
import { uploadFile } from "./api";
import { acceptList, citationHash, formatOfName, locatorText } from "./logic";

const FORMATS = [{ format: "xlsx", media_type: "x", label: "Excel (XLSX)" }, { format: "md", media_type: "text/markdown", label: "Markdown" }];

describe("accepted files and cited locations", () => {
  it("derives extensions from the server's list", () => {
    expect(acceptList(FORMATS)).toBe(".xlsx,.md,.markdown");
    expect(formatOfName("Ventas 2026.XLSX", FORMATS)?.format).toBe("xlsx");
    expect(formatOfName("notas.markdown", FORMATS)?.format).toBe("md");
    expect(formatOfName("macro.xlsm", FORMATS)).toBeNull();
    expect(formatOfName("sinextension", FORMATS)).toBeNull();
  });
  it("names the position in the words of each format and links to the cited rows", () => {
    expect(locatorText(undefined, 3)).toBe("pág. 3");
    expect(locatorText({ kind: "sheet", sheet: "Ventas", range: "C2:C5" }, 1)).toBe("hoja «Ventas», rango C2:C5");
    expect(locatorText({ kind: "slide", slide: 4 }, 4)).toBe("diapositiva 4");
    expect(locatorText({ kind: "lines", line_start: 5, line_end: 9 }, 1)).toBe("líneas 5–9");
    const href = citationHash({ document_id: "3f2b1c4d-1111-4222-8333-944455556666", version: 1, page: 2,
                                locator: { kind: "sheet", sheet: "Ventas", range: "C120:C150" } });
    expect(href).toContain("r=120");
    expect(href).toContain("p=2");
  });
});

/** Minimal XMLHttpRequest of the block upload: the first block fails on the network once. */
class FakeXhr {
  static sent: { offset: number; size: number }[] = [];
  static failures = 1;
  upload = { onprogress: null as null | ((e: { loaded: number }) => void) };
  status = 0; responseText = ""; headers: Record<string, string> = {};
  onload: null | (() => void) = null; onerror: null | (() => void) = null; onabort: null | (() => void) = null;
  open() {}
  setRequestHeader(k: string, v: string) { this.headers[k] = v; }
  abort() { this.onabort?.(); }
  send(block: Blob) {
    queueMicrotask(() => {
      const offset = Number(this.headers["Upload-Offset"]);
      if (FakeXhr.failures-- > 0) { this.onerror?.(); return; }
      FakeXhr.sent.push({ offset, size: block.size });
      this.status = 200;
      this.responseText = JSON.stringify({ id: "s1", size_bytes: 10, received_bytes: offset + block.size, chunk_bytes: 4, state: "open" });
      this.onload?.();
    });
  }
}

describe("resumable upload", () => {
  afterEach(() => { vi.unstubAllGlobals(); });
  it("sends the file in blocks, resumes from the server position after a failure and completes", async () => {
    FakeXhr.sent = []; FakeXhr.failures = 1;
    vi.stubGlobal("XMLHttpRequest", FakeXhr);
    vi.stubGlobal("window", { setTimeout, clearTimeout, dispatchEvent: () => true });
    const session = { id: "s1", size_bytes: 10, received_bytes: 0, chunk_bytes: 4, state: "open", result_document_id: null };
    const calls: string[] = [];
    vi.stubGlobal("fetch", async (url: string, init: { method: string }) => {
      calls.push(`${init.method} ${url}`);
      const body = url.endsWith("/complete") ? { id: "doc1" } : session;
      return new Response(JSON.stringify(body), { status: 200 });
    });
    const progress: number[] = [];
    const file = new File(["0123456789"], "a.csv");
    const doc = await uploadFile(file, {}, (f) => progress.push(f), undefined, async () => {}).promise;
    expect(doc.id).toBe("doc1");
    expect(FakeXhr.sent).toEqual([{ offset: 0, size: 4 }, { offset: 4, size: 4 }, { offset: 8, size: 2 }]);
    expect(progress.at(-1)).toBe(1);
    expect(calls).toEqual(["POST /api/v2/files/uploads", "GET /api/v2/files/uploads/s1", "POST /api/v2/files/uploads/s1/complete"]);
  });
});
