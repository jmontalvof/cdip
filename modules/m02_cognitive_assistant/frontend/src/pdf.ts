// PDF.js (Apache-2.0) loader. Everything is served from the portal itself: worker, standard fonts, CMaps, ICC profiles
// and wasm decoders are copied to /pdfjs/ at build time. PDF.js 6 does not evaluate code for fonts, so the strict CSP (no unsafe-eval) holds.
import * as pdfjs from "pdfjs-dist";
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";

pdfjs.GlobalWorkerOptions.workerSrc = workerUrl;

export type PdfDoc = pdfjs.PDFDocumentProxy;
export type PdfViewport = ReturnType<pdfjs.PDFPageProxy["getViewport"]>;
export const TextLayer = pdfjs.TextLayer;

export function loadPdf(url: string): { promise: Promise<PdfDoc>; destroy: () => void } {
  const task = pdfjs.getDocument({
    url, withCredentials: true, enableXfa: false,
    standardFontDataUrl: "/pdfjs/standard_fonts/", cMapUrl: "/pdfjs/cmaps/", cMapPacked: true,
    wasmUrl: "/pdfjs/wasm/", iccUrl: "/pdfjs/iccs/",
  });
  return { promise: task.promise, destroy: () => void task.destroy() };
}
