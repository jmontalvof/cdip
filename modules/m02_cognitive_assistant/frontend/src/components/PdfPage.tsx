// One PDF page: canvas + selectable text layer + an overlay for highlights and editor interactions.
import { useEffect, useRef, useState, type ReactNode } from "react";
import { t } from "../i18n";
import { TextLayer, type PdfDoc, type PdfViewport } from "../pdf";

export interface PageView { viewport: PdfViewport; width: number; height: number; scale: number }

export function PdfPage({ pdf, pageNumber, scale, highlight, onReady, overlay, testId = "pdf-page" }: {
  pdf: PdfDoc; pageNumber: number; scale: number; highlight?: [number, number, number, number] | null;
  onReady?: (v: PageView) => void; overlay?: (v: PageView) => ReactNode; testId?: string;
}) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const textRef = useRef<HTMLDivElement>(null);
  const [view, setView] = useState<PageView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const hlRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let cancelled = false;
    let renderTask: { cancel: () => void; promise: Promise<unknown> } | null = null;
    let textLayer: InstanceType<typeof TextLayer> | null = null;
    (async () => {
      try {
        const page = await pdf.getPage(pageNumber);
        if (cancelled) return;
        const viewport = page.getViewport({ scale });
        const canvas = canvasRef.current!;
        const dpr = Math.min(window.devicePixelRatio || 1, 2);
        canvas.width = Math.floor(viewport.width * dpr);
        canvas.height = Math.floor(viewport.height * dpr);
        canvas.style.width = `${Math.floor(viewport.width)}px`;
        canvas.style.height = `${Math.floor(viewport.height)}px`;
        renderTask = page.render({ canvas, viewport, transform: dpr !== 1 ? [dpr, 0, 0, dpr, 0, 0] : undefined });
        await renderTask.promise;
        if (cancelled) return;
        const container = textRef.current!;
        container.replaceChildren();
        textLayer = new TextLayer({ textContentSource: page.streamTextContent(), container, viewport });
        await textLayer.render();
        if (cancelled) return;
        const v = { viewport, width: viewport.width, height: viewport.height, scale };
        setView(v);
        setError(null);
        onReady?.(v);
      } catch (e) {
        // Cancelled renders (page or document changed) are not errors; anything else is shown in Spanish.
        if (!cancelled && (e as Error)?.name !== "RenderingCancelledException") setError(t("viewer.renderError"));
      }
    })();
    return () => { cancelled = true; renderTask?.cancel(); textLayer?.cancel(); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pdf, pageNumber, scale]);

  useEffect(() => {
    if (highlight && view && hlRef.current) hlRef.current.scrollIntoView({ block: "center", behavior: "smooth" });
  }, [highlight, view]);

  return (
    <div className="pdf-page" data-testid={testId} data-page={pageNumber} data-ready={view ? "true" : "false"}
         style={{ width: view?.width, height: view?.height, ["--total-scale-factor" as string]: scale, ["--scale-factor" as string]: scale }}>
      <canvas ref={canvasRef} />
      <div ref={textRef} className="textLayer" data-testid={`${testId}-text`} />
      {highlight && view && (
        // Extraction boxes are [x0, top, x1, bottom] in points from the top-left corner of the page.
        <div ref={hlRef} className="cite-highlight" data-testid="citation-highlight"
             style={{ left: highlight[0] * scale - 3, top: highlight[1] * scale - 3,
                      width: (highlight[2] - highlight[0]) * scale + 6, height: (highlight[3] - highlight[1]) * scale + 6 }} />
      )}
      {view && overlay?.(view)}
      {error && <div className="pdf-error" data-testid="pdf-error">{error}</div>}
    </div>
  );
}
