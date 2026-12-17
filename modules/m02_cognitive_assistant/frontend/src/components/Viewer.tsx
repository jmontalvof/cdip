// Document viewer: PDF with PDF.js (zoom, selectable text, citation highlight); other formats as their extracted
// units (sheets with their rows, slides, sections, line blocks), download and quick actions.
import { useEffect, useRef, useState } from "react";
import { api, contentUrl } from "../api";
import { t } from "../i18n";
import { isPdf, parseBbox, PDF_MEDIA, routeHash } from "../logic";
import { loadPdf, type PdfDoc } from "../pdf";
import type { Dataset, DatasetRows, Doc, Version } from "../types";
import { useDocuments } from "./Common";
import { StatusBadge, useProcessing } from "./Documents";
import { PdfPage } from "./PdfPage";
import { Notice } from "./Shell";

/** Loads a PDF. When the URL changes (e.g. a new draft revision) the previous document stays on screen until the new
 * one is ready, and only then is it released: a page never renders with a destroyed document. */
export function usePdf(url: string | null): { pdf: PdfDoc | null; error: string | null } {
  const [pdf, setPdf] = useState<PdfDoc | null>(null);
  const [error, setError] = useState<string | null>(null);
  const current = useRef<{ doc: PdfDoc; destroy: () => void } | null>(null);
  useEffect(() => {
    if (!url) return;
    const task = loadPdf(url);
    let alive = true;
    task.promise.then((d) => {
      if (!alive) { task.destroy(); return; }
      const previous = current.current;
      current.current = { doc: d, destroy: task.destroy };
      setPdf(d);
      setError(null);
      if (previous) window.setTimeout(previous.destroy, 2000);  // after the pages switched to the new document
    }).catch((e) => { if (alive) setError(/password/i.test(String(e?.name)) ? t("viewer.protected") : t("viewer.loadError")); });
    return () => { alive = false; };
  }, [url]);
  useEffect(() => () => { current.current?.destroy(); current.current = null; }, []);
  return { pdf: url ? pdf : null, error };
}

const ROWS = 50;

/** One unit of a non-PDF document: the rows of a sheet (from the cited row when there is one) or its text. */
function UnitView({ docId, version, unit, fromRow }: { docId: string; version: number; unit: number; fromRow: number | null }) {
  const [dataset, setDataset] = useState<Dataset | null>(null);
  const [text, setText] = useState<string | null>(null);
  const [rows, setRows] = useState<DatasetRows | null>(null);
  const [start, setStart] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let alive = true;
    setDataset(null); setRows(null); setText(null); setError(null);
    Promise.all([api.datasets(docId, version), api.pages(docId, version, unit)]).then(([d, p]) => {
      if (!alive) return;
      const found = d.items.find((x) => x.idx === unit - 1) ?? null;
      setDataset(found);
      setStart(found ? Math.max(found.first_row, fromRow ?? found.first_row) : null);
      setText(p.items[0]?.text ?? "");
    }).catch((e) => { if (alive) setError((e as Error).message); });
    return () => { alive = false; };
  }, [docId, version, unit, fromRow]);
  useEffect(() => {
    if (!dataset || start === null) return;
    let alive = true;
    api.datasetRows(docId, version, dataset.idx, start, ROWS).then((r) => { if (alive) setRows(r); })
      .catch((e) => { if (alive) setError((e as Error).message); });
    return () => { alive = false; };
  }, [docId, version, dataset, start]);
  if (error) return <Notice kind="error" testId="viewer-error">{error}</Notice>;
  if (!dataset) return text === null ? <p className="muted">{t("common.loading")}</p> : <pre className="unit-text" data-testid="unit-text">{text}</pre>;
  return (
    <div data-testid="dataset-view">
      <p className="muted small">{t("viewer.dataset", { sheet: dataset.sheet ?? dataset.name, rows: dataset.row_count, a: dataset.first_row, b: dataset.last_row })}</p>
      <div className="toolbar">
        <button className="btn small" type="button" disabled={!start || start <= dataset.first_row}
                onClick={() => setStart(Math.max(dataset.first_row, (start ?? 0) - ROWS))}>‹ {t("viewer.prevRows")}</button>
        <button className="btn small" type="button" data-testid="rows-next" disabled={!rows?.rows.length || rows.rows[rows.rows.length - 1].row >= dataset.last_row}
                onClick={() => setStart(rows!.rows[rows!.rows.length - 1].row + 1)}>{t("viewer.nextRows")} ›</button>
      </div>
      <div className="table-wrap">
        <table className="table" data-testid="dataset-rows">
          <thead><tr><th>{t("viewer.row")}</th>{rows?.columns.map((c) => <th key={c.letter}>{c.letter} · {c.name}</th>)}</tr></thead>
          <tbody>{rows?.rows.map((r) => (
            <tr key={r.row} data-row={r.row} className={r.row === fromRow ? "cited-row" : undefined}>
              <th>{r.row}</th>{r.cells.map((v, i) => <td key={i}>{v}</td>)}
            </tr>))}</tbody>
        </table>
      </div>
    </div>
  );
}

export function ViewerView({ docId, params, navigate }: { docId: string | null; params: Record<string, string>; navigate: (h: string) => void }) {
  const { docs } = useDocuments();
  const [doc, setDoc] = useState<Doc | null>(null);
  const [versions, setVersions] = useState<Version[]>([]);
  const [error, setError] = useState<string | null>(null);
  const version = Number(params.v) || doc?.current_version || 0;
  const [page, setPage] = useState(Number(params.p) || 1);
  const [scale, setScale] = useState(1.25);
  const bbox = parseBbox(params.b);
  const proc = useProcessing(docId ? [docId] : []);
  useEffect(() => { setPage(Number(params.p) || 1); }, [params.p, docId]);
  useEffect(() => {
    if (!docId) return;
    Promise.all([api.document(docId), api.versions(docId)]).then(([d, v]) => { setDoc(d); setVersions(v.items); setError(null); })
      .catch((e) => setError((e as Error).message));
  }, [docId]);
  const media = versions.find((v) => v.version === version)?.media_type;
  const isPdfVersion = media === undefined ? null : media === PDF_MEDIA;
  const [units, setUnits] = useState(0);
  useEffect(() => {
    setUnits(0);
    if (docId && version && isPdfVersion === false) api.processed(docId, version).then((d) => setUnits(d.page_count)).catch(() => setUnits(0));
  }, [docId, version, isPdfVersion, proc[docId ?? ""]?.status]);
  const { pdf, error: pdfError } = usePdf(docId && version && isPdfVersion ? contentUrl(docId, version) : null);
  const pages = isPdfVersion === false ? units : pdf?.numPages ?? 0;

  if (!docId) {
    return (
      <section className="page" data-testid="view-visor">
        <header className="page-head"><h1>{t("menu.viewer")}</h1></header>
        <p className="muted">{t("viewer.pick")}</p>
        <ul className="list">{docs.map((d) => (
          <li key={d.id} className="list-row"><a className="grow" data-testid="viewer-pick" href={routeHash("visor", d.id)}
            onClick={(e) => { e.preventDefault(); navigate(routeHash("visor", d.id)); }}>{d.title}</a></li>))}</ul>
      </section>
    );
  }
  const go = (p: number) => setPage(Math.max(1, Math.min(pages || 1, p)));
  return (
    <section className="page viewer" data-testid="view-visor" data-doc-id={docId} data-version={version} data-page={page}>
      <header className="page-head">
        <h1 data-testid="viewer-title">{doc?.title ?? "…"}</h1>
        <StatusBadge p={proc[docId]} />
      </header>
      <div className="toolbar" data-testid="viewer-toolbar">
        <select value={version} data-testid="viewer-version" onChange={(e) => navigate(routeHash("visor", docId, { v: e.target.value, p: 1 }))}>
          {[...versions].sort((a, b) => b.version - a.version).map((v) => (
            <option key={v.version} value={v.version}>{t("viewer.versionN", { v: v.version })}{v.version === doc?.current_version ? ` · ${t("versions.current")}` : ""}</option>))}
        </select>
        <button className="btn small" type="button" onClick={() => go(page - 1)} disabled={page <= 1} data-testid="viewer-prev">‹</button>
        <span data-testid="viewer-page">{t("viewer.pageOf", { p: page, n: pages || "…" })}</span>
        <button className="btn small" type="button" onClick={() => go(page + 1)} disabled={page >= pages} data-testid="viewer-next">›</button>
        <input type="number" min={1} max={pages || 1} value={page} onChange={(e) => go(Number(e.target.value))} className="page-input" aria-label={t("viewer.goTo")} />
        {isPdfVersion !== false && <>
          <button className="btn small" type="button" onClick={() => setScale((s) => Math.max(0.5, s - 0.25))} aria-label={t("viewer.zoomOut")}>−</button>
          <span>{Math.round(scale * 100)} %</span>
          <button className="btn small" type="button" onClick={() => setScale((s) => Math.min(3, s + 0.25))} aria-label={t("viewer.zoomIn")}>＋</button>
        </>}
        <span className="grow" />
        <a className="btn small" href={contentUrl(docId, version || 1)} download data-testid="viewer-download">{t("docs.download")}</a>
        {doc && isPdf(doc) && <button className="btn small" type="button" onClick={() => navigate(routeHash("editor", docId))} data-testid="viewer-edit">{t("docs.edit")}</button>}
        <button className="btn small" type="button" onClick={() => navigate(routeHash("versiones", docId))}>{t("docs.versions")}</button>
        <button className="btn small primary" type="button" onClick={() => navigate(routeHash("chat", null, { docs: docId }))}>{t("docs.ask")}</button>
      </div>
      {error && <Notice kind="error">{error}</Notice>}
      {pdfError && <Notice kind="error" testId="viewer-error">{pdfError}</Notice>}
      {version !== doc?.current_version && doc && <Notice kind="warn">{t("viewer.oldVersion", { v: version, c: doc.current_version })}</Notice>}
      {params.l && <Notice testId="viewer-location">{t("viewer.cited", { where: params.l })}</Notice>}
      {isPdfVersion === false ? (
        <div className="unit-stage" data-testid="unit-stage">
          {units > 0 ? <UnitView docId={docId} version={version} unit={Math.min(Math.max(1, page), units)}
                                 fromRow={params.r && Number(params.p) === page ? Number(params.r) : null} />
            : <p className="muted">{t("viewer.notProcessed")}</p>}
        </div>
      ) : (
        <div className="pdf-stage" data-testid="pdf-stage">
          {pdf && <PdfPage pdf={pdf} pageNumber={Math.min(page, pages)} scale={scale} highlight={bbox && Number(params.p) === page ? bbox : null} />}
          {!pdf && !pdfError && <p className="muted">{t("common.loading")}</p>}
        </div>
      )}
    </section>
  );
}
