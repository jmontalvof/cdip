// PDF editor. Every change is applied by the server to a working copy of the stored version; nothing reaches the
// repository until the user validates the fidelity, reviews the preview and confirms. Coordinates are converted from
// the screen to PDF user space with PDF.js (rotation and page offsets included).
import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, draftUrl, originalUrl } from "../api";
import { t, type UiKey } from "../i18n";
import { mergeLineRects, moveItem, normRect, parseRanges, routeHash, type Rect } from "../logic";
import type { EditOp, EditorSession, ValidationReport } from "../types";
import { isPdf } from "../logic";
import { DocPicker, useDocuments } from "./Common";
import { PdfPage, type PageView } from "./PdfPage";
import { Notice } from "./Shell";
import { usePdf } from "./Viewer";

type Tool = "select" | "text" | "note" | "freetext" | "image";
interface Selection { text: string; rects: Rect[] }

const sessionKey = (docId: string) => `cdip.editor.${docId}`;

function toPdf(v: PageView, x: number, y: number): [number, number] {
  const [px, py] = v.viewport.convertToPdfPoint(x, y) as [number, number];
  return [Math.round(px * 100) / 100, Math.round(py * 100) / 100];
}

function readBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result).replace(/^data:[^,]*,/, ""));
    r.onerror = () => reject(r.error);
    r.readAsDataURL(file);
  });
}

export function EditorView({ docId, navigate }: { docId: string | null; navigate: (h: string) => void }) {
  const all = useDocuments().docs;
  const docs = all.filter(isPdf);  // the editor works on PDF only
  const [sess, setSess] = useState<EditorSession | null>(null);
  const [rev, setRev] = useState(0);
  const [page, setPage] = useState(1);
  const [scale, setScale] = useState(1.25);
  const [tool, setTool] = useState<Tool>("select");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const [report, setReport] = useState<ValidationReport | null>(null);
  const [sel, setSel] = useState<Selection | null>(null);
  const [view, setView] = useState<PageView | null>(null);
  const [drag, setDrag] = useState<{ x0: number; y0: number; x1: number; y1: number } | null>(null);
  const [showOriginal, setShowOriginal] = useState(false);
  // tool parameters
  const [text, setText] = useState("");
  const [size, setSize] = useState(12);
  const [color, setColor] = useState("#c00000");
  const [image, setImage] = useState<string | null>(null);
  const [replacement, setReplacement] = useState("");
  const [comment, setComment] = useState("");
  const [instruction, setInstruction] = useState(t("editor.aiDefault"));
  const [suggestion, setSuggestion] = useState<string | null>(null);
  const [mergeDoc, setMergeDoc] = useState<string[]>([]);
  const [mergeAt, setMergeAt] = useState<"end" | "after">("end");
  const [ranges, setRanges] = useState("");
  const [description, setDescription] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const pageRef = useRef<HTMLDivElement>(null);

  // open (or resume) the editing session for this document
  useEffect(() => {
    if (!docId) return;
    let alive = true;
    setSess(null); setError(null); setReport(null);
    (async () => {
      const saved = window.sessionStorage.getItem(sessionKey(docId));
      try {
        let s: EditorSession | null = null;
        if (saved) s = await api.editorGet(saved).catch(() => null);
        if (!s || s.document_id !== docId) s = await api.editorOpen(docId);
        if (!alive) return;
        window.sessionStorage.setItem(sessionKey(docId), s.id);
        setSess(s); setPage(1); setRev((r) => r + 1);
      } catch (e) {
        if (alive) setError((e as Error).message);
      }
    })();
    return () => { alive = false; };
  }, [docId]);

  const { pdf } = usePdf(sess ? draftUrl(sess.id, rev) : null);
  const { pdf: original } = usePdf(sess && showOriginal ? originalUrl(sess.id) : null);
  const pages = sess?.pages ?? 0;
  const can = (op: EditOp) => !!sess?.analysis.operations.includes(op);
  useEffect(() => { if (page > pages && pages) setPage(pages); }, [pages, page]);

  const run = useCallback(async (label: string, fn: () => Promise<EditorSession>, after?: () => void) => {
    if (!sess) return;
    setBusy(label); setError(null); setInfo(null);
    try {
      const s = await fn();
      setSess(s); setRev((r) => r + 1); setReport(s.validation); setSel(null); setSuggestion(null); setConfirmed(false);
      after?.();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : t("error.generic"));
    } finally {
      setBusy(null);
    }
  }, [sess]);
  const op = (label: string, body: Record<string, unknown>, after?: () => void) => run(label, () => api.editorOp(sess!.id, body), after);

  // ---- text selection on the text layer (select tool)
  const captureSelection = () => {
    if (tool !== "select" || !view || !pageRef.current) return;
    const s = window.getSelection();
    const str = s?.toString().replace(/\s+/g, " ").trim() ?? "";
    if (!s || !str || s.rangeCount === 0) { setSel(null); return; }
    const box = pageRef.current.querySelector(".pdf-page")!.getBoundingClientRect();
    const rects: Rect[] = [];
    for (const r of Array.from(s.getRangeAt(0).getClientRects())) {
      if (r.width < 1 || r.height < 1) continue;
      const [ax, ay] = toPdf(view, r.left - box.left, r.top - box.top);
      const [bx, by] = toPdf(view, r.right - box.left, r.bottom - box.top);
      rects.push(normRect(ax, ay, bx, by));
    }
    if (rects.length) { setSel({ text: str.slice(0, 500), rects: mergeLineRects(rects) }); setReplacement(str.slice(0, 500)); setSuggestion(null); }
  };

  // ---- placing tools (overlay)
  const local = (e: React.PointerEvent) => {
    const b = (e.currentTarget as HTMLElement).getBoundingClientRect();
    return [e.clientX - b.left, e.clientY - b.top] as const;
  };
  const onDown = (e: React.PointerEvent) => {
    if (!view) return;
    const [x, y] = local(e);
    if (tool === "text") {
      if (!text.trim()) { setError(t("editor.needText")); return; }
      const [px, py] = toPdf(view, x, y);
      void op(t("editor.addText"), { op: "add_text", page, x: px, y: py, text, size, color }, () => setText(""));
    } else if (tool === "note") {
      if (!text.trim()) { setError(t("editor.needText")); return; }
      const [px, py] = toPdf(view, x, y);
      void op(t("editor.note"), { op: "note", page, x: px, y: py, text }, () => setText(""));
    } else if (tool === "freetext" || tool === "image") {
      (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
      setDrag({ x0: x, y0: y, x1: x, y1: y });
    }
  };
  const onMove = (e: React.PointerEvent) => { if (drag) { const [x, y] = local(e); setDrag({ ...drag, x1: x, y1: y }); } };
  const onUp = () => {
    if (!drag || !view) return;
    const d = drag;
    setDrag(null);
    if (Math.abs(d.x1 - d.x0) < 8 || Math.abs(d.y1 - d.y0) < 8) return;
    const [ax, ay] = toPdf(view, d.x0, d.y0);
    const [bx, by] = toPdf(view, d.x1, d.y1);
    const rect = normRect(ax, ay, bx, by);
    if (tool === "freetext") {
      if (!text.trim()) { setError(t("editor.needText")); return; }
      void op(t("editor.freetext"), { op: "freetext", page, rect, text, size: Math.min(size, 48) }, () => setText(""));
    } else if (tool === "image") {
      if (!image) { setError(t("editor.needImage")); return; }
      void op(t("editor.image"), { op: "add_image", page, rect, image_base64: image });
    }
  };

  const order = Array.from({ length: pages }, (_, i) => i + 1);
  const validate = async () => {
    if (!sess) return;
    setBusy(t("editor.validating")); setError(null);
    try { setReport(await api.editorValidate(sess.id)); } catch (e) { setError((e as Error).message); } finally { setBusy(null); }
  };
  const commit = async () => {
    if (!sess || !confirmed) return;
    setBusy(t("editor.saving")); setError(null);
    try {
      await api.editorCommit(sess.id, description.trim());
      window.sessionStorage.removeItem(sessionKey(sess.document_id));
      navigate(routeHash("versiones", sess.document_id, { saved: 1 }));
    } catch (e) { setError((e as Error).message); } finally { setBusy(null); }
  };
  const discard = async () => {
    if (!sess || (sess.modified && !window.confirm(t("editor.confirmDiscard")))) return;
    await api.editorClose(sess.id).catch(() => undefined);
    window.sessionStorage.removeItem(sessionKey(sess.document_id));
    navigate(routeHash("documentos"));
  };
  const split = async () => {
    if (!sess) return;
    const r = parseRanges(ranges, pages);
    if (!r) { setError(t("editor.badRanges")); return; }
    setBusy(t("editor.split")); setError(null);
    try {
      const res = await api.editorSplit(sess.id, r);
      setInfo(t("editor.splitDone", { n: res.documents.length }));
      setRanges("");
    } catch (e) { setError((e as Error).message); } finally { setBusy(null); }
  };
  const askAi = async () => {
    if (!sel) return;
    setBusy(t("editor.aiThinking")); setError(null); setSuggestion(null);
    try {
      const r = await api.rewrite(sel.text, instruction);
      if (r.status !== "ok" || !r.suggestion) setError(r.message || t("editor.aiNone"));
      else setSuggestion(r.suggestion);
    } catch (e) { setError((e as Error).message); } finally { setBusy(null); }
  };

  if (!docId) {
    return (
      <section className="page" data-testid="view-editor">
        <header className="page-head"><h1>{t("menu.editor")}</h1></header>
        <p className="muted">{t("editor.pick")}</p>
        <ul className="list">{docs.map((d) => (
          <li key={d.id} className="list-row"><a className="grow" data-testid="editor-pick" href={routeHash("editor", d.id)}
            onClick={(e) => { e.preventDefault(); navigate(routeHash("editor", d.id)); }}>{d.title}</a></li>))}</ul>
      </section>
    );
  }

  const rec = sess?.page_map[page - 1];
  const editable = !!sess?.analysis.editable;
  return (
    <section className="page editor" data-testid="view-editor" data-session={sess?.id ?? ""} data-pages={pages} data-rev={rev}
             data-modified={sess?.modified ? "true" : "false"} data-busy={busy ? "true" : "false"}>
      <header className="page-head">
        <h1>{t("menu.editor")}: <span data-testid="editor-title">{sess?.title ?? "…"}</span></h1>
        <span className="muted small">{sess ? t("editor.basedOn", { v: sess.version }) : ""}</span>
      </header>
      {error && <Notice kind="error" testId="editor-error">{error}</Notice>}
      {info && <Notice kind="ok" testId="editor-info">{info}</Notice>}
      {busy && <Notice testId="editor-busy"><span className="spinner" /> {busy}…</Notice>}
      {sess && !editable && <Notice kind="warn" testId="editor-not-editable">{sess.analysis.reason}</Notice>}
      {sess?.analysis.warnings.map((w, i) => <Notice key={i} kind="warn" testId="editor-warning">{w}</Notice>)}
      {sess && (
        <div className="editor-grid">
          {/* pages */}
          <aside className="editor-pages card" data-testid="editor-pages">
            <h3>{t("editor.pages")}</h3>
            {order.map((n) => {
              const r = sess.page_map[n - 1];
              return (
                <button key={n} type="button" className={`page-chip ${n === page ? "active" : ""}`} data-testid="editor-page-chip"
                        onClick={() => setPage(n)}>
                  {n}{r?.origin === null ? ` · ${t(r.source === "merge" ? "editor.merged" : "editor.blank")}` : ""}
                  {r?.rotation ? ` · ${r.rotation}°` : ""}{r?.zones.length ? " ✎" : ""}
                </button>
              );
            })}
            <div className="stack">
              <button className="btn small" type="button" disabled={!can("rotate") || !!busy} data-testid="op-rotate-left"
                      onClick={() => void op(t("editor.rotate"), { op: "rotate", pages: [page], angle: 270 })}>⟲ {t("editor.rotateLeft")}</button>
              <button className="btn small" type="button" disabled={!can("rotate") || !!busy} data-testid="op-rotate-right"
                      onClick={() => void op(t("editor.rotate"), { op: "rotate", pages: [page], angle: 90 })}>⟳ {t("editor.rotateRight")}</button>
              <button className="btn small" type="button" disabled={!can("reorder") || page <= 1 || !!busy} data-testid="op-move-up"
                      onClick={() => void op(t("editor.move"), { op: "reorder", order: moveItem(order, page - 1, -1) }, () => setPage(page - 1))}>↑ {t("editor.moveUp")}</button>
              <button className="btn small" type="button" disabled={!can("reorder") || page >= pages || !!busy} data-testid="op-move-down"
                      onClick={() => void op(t("editor.move"), { op: "reorder", order: moveItem(order, page - 1, 1) }, () => setPage(page + 1))}>↓ {t("editor.moveDown")}</button>
              <button className="btn small" type="button" disabled={!can("insert_blank") || !!busy} data-testid="op-insert-blank"
                      onClick={() => void op(t("editor.insertBlank"), { op: "insert_blank", at: page + 1 }, () => setPage(page + 1))}>＋ {t("editor.insertBlank")}</button>
              <button className="btn small danger" type="button" disabled={!can("delete") || pages <= 1 || !!busy} data-testid="op-delete"
                      onClick={() => { if (window.confirm(t("editor.confirmDeletePage", { p: page }))) void op(t("editor.deletePage"), { op: "delete", pages: [page] }); }}>
                🗑 {t("editor.deletePage")}</button>
            </div>
          </aside>

          {/* page */}
          <div className="editor-stage">
            <div className="toolbar" data-testid="editor-toolbar">
              {(["select", "text", "note", "freetext", "image"] as Tool[]).map((tl) => (
                <button key={tl} type="button" className={`btn small ${tool === tl ? "primary" : ""}`} data-testid={`tool-${tl}`}
                        disabled={tl !== "select" && !can(({ text: "add_text", note: "note", freetext: "freetext", image: "add_image" } as const)[tl])}
                        onClick={() => { setTool(tl); setSel(null); }}>{t(`tool.${tl}` as UiKey)}</button>
              ))}
              <span className="grow" />
              <button className="btn small" type="button" onClick={() => setPage(Math.max(1, page - 1))} disabled={page <= 1}>‹</button>
              <span data-testid="editor-page">{t("viewer.pageOf", { p: page, n: pages })}</span>
              <button className="btn small" type="button" onClick={() => setPage(Math.min(pages, page + 1))} disabled={page >= pages}>›</button>
              <button className="btn small" type="button" onClick={() => setScale((s) => Math.max(0.5, s - 0.25))}>−</button>
              <button className="btn small" type="button" onClick={() => setScale((s) => Math.min(3, s + 0.25))}>＋</button>
              <label className="small"><input type="checkbox" checked={showOriginal} onChange={(e) => setShowOriginal(e.target.checked)}
                                              data-testid="editor-show-original" /> {t("editor.showOriginal")}</label>
            </div>
            <div className="muted small">{t(`tool.${tool}.help` as UiKey)}</div>
            <div className="pdf-stage side-by-side">
              <div ref={pageRef} onMouseUp={captureSelection} onKeyUp={captureSelection} data-testid="editor-canvas" data-tool={tool}>
                {pdf && pages > 0 && (
                  <PdfPage pdf={pdf} pageNumber={Math.min(page, pdf.numPages)} scale={scale} testId="editor-page-view" onReady={setView}
                    overlay={() => tool === "select" ? null : (
                      <div className="edit-overlay" data-testid="edit-overlay" onPointerDown={onDown} onPointerMove={onMove} onPointerUp={onUp}>
                        {drag && <div className="drag-rect" style={{ left: Math.min(drag.x0, drag.x1), top: Math.min(drag.y0, drag.y1),
                          width: Math.abs(drag.x1 - drag.x0), height: Math.abs(drag.y1 - drag.y0) }} />}
                      </div>)} />
                )}
              </div>
              {showOriginal && original && (
                <div className="original-pane" data-testid="editor-original">
                  <div className="muted small">{rec?.origin !== null && rec?.origin !== undefined ? t("editor.originalPage", { p: rec.origin + 1 }) : t("editor.noOriginal")}</div>
                  {rec?.origin !== null && rec?.origin !== undefined && <PdfPage pdf={original} pageNumber={rec.origin + 1} scale={scale * 0.75} testId="original-page" />}
                </div>
              )}
            </div>
          </div>

          {/* tools panel */}
          <aside className="editor-panel card" data-testid="editor-panel">
            {tool !== "select" && (
              <div className="stack" data-testid="tool-options">
                <h3>{t(`tool.${tool}` as UiKey)}</h3>
                {tool === "image" ? (
                  <input type="file" accept="image/png,image/jpeg" data-testid="image-input"
                         onChange={async (e) => { const f = e.target.files?.[0]; setImage(f ? await readBase64(f) : null); }} />
                ) : (
                  <textarea rows={3} maxLength={2000} value={text} onChange={(e) => setText(e.target.value)} placeholder={t("editor.textPlaceholder")} data-testid="tool-input" />
                )}
                {(tool === "text" || tool === "freetext") && (
                  <div className="row">
                    <label className="small">{t("editor.size")} <input type="number" min={4} max={96} value={size} onChange={(e) => setSize(Number(e.target.value))} className="num" /></label>
                    {tool === "text" && <label className="small">{t("editor.color")} <input type="color" value={color} onChange={(e) => setColor(e.target.value)} /></label>}
                  </div>
                )}
              </div>
            )}
            {tool === "select" && (
              <div className="stack" data-testid="selection-panel">
                <h3>{t("editor.selection")}</h3>
                {!sel && <p className="muted small">{t("editor.selectHelp")}</p>}
                {sel && (
                  <>
                    <blockquote className="small" data-testid="selected-text">{sel.text}</blockquote>
                    <input placeholder={t("editor.commentOptional")} value={comment} onChange={(e) => setComment(e.target.value)} maxLength={2000} />
                    <button className="btn small" type="button" disabled={!can("highlight") || !!busy} data-testid="op-highlight"
                            onClick={() => void op(t("editor.highlight"), { op: "highlight", page, rects: sel.rects, comment }, () => setComment(""))}>🖍 {t("editor.highlight")}</button>
                    <label className="small">{t("editor.replaceWith")}
                      <input value={replacement} onChange={(e) => setReplacement(e.target.value)} maxLength={500} data-testid="replace-input" /></label>
                    <button className="btn small" type="button" disabled={!can("replace_text") || !!busy || replacement === sel.text} data-testid="op-replace"
                            onClick={() => void op(t("editor.replace"), { op: "replace_text", page, search: sel.text, replacement })}>{t("editor.replace")}</button>
                    <div className="ai-box">
                      <label className="small">{t("editor.aiInstruction")}
                        <input value={instruction} onChange={(e) => setInstruction(e.target.value)} maxLength={500} data-testid="ai-instruction" /></label>
                      <button className="btn small" type="button" disabled={!!busy} onClick={() => void askAi()} data-testid="ai-suggest">✨ {t("editor.aiSuggest")}</button>
                      {suggestion && (
                        <div className="stack" data-testid="ai-suggestion">
                          <div className="small muted">{t("editor.aiPreview")}</div>
                          <div className="diff-line removed small">− {sel.text}</div>
                          <div className="diff-line added small">+ {suggestion}</div>
                          <button className="btn small primary" type="button" disabled={!can("replace_text") || !!busy} data-testid="ai-apply"
                                  onClick={() => void op(t("editor.replace"), { op: "replace_text", page, search: sel.text, replacement: suggestion })}>{t("editor.aiApply")}</button>
                          <button className="btn small" type="button" disabled={!can("highlight") || !!busy}
                                  onClick={() => void op(t("editor.highlight"), { op: "highlight", page, rects: sel.rects, comment: `${t("editor.aiCommentPrefix")}: ${suggestion}` })}>
                            {t("editor.aiAsComment")}</button>
                          <button className="btn small ghost" type="button" onClick={() => setSuggestion(null)}>{t("common.cancel")}</button>
                        </div>
                      )}
                    </div>
                  </>
                )}
              </div>
            )}
            <div className="stack">
              <h3>{t("editor.documentOps")}</h3>
              <div className="small">{t("editor.mergeHelp")}</div>
              <DocPicker docs={docs.filter((d) => d.id !== docId)} selected={mergeDoc} onChange={setMergeDoc} multiple={false} testId="merge-picker" />
              <select value={mergeAt} onChange={(e) => setMergeAt(e.target.value as "end" | "after")}>
                <option value="end">{t("editor.mergeEnd")}</option><option value="after">{t("editor.mergeAfter", { p: page })}</option>
              </select>
              <button className="btn small" type="button" disabled={!can("merge") || !mergeDoc.length || !!busy} data-testid="op-merge"
                      onClick={() => void op(t("editor.merge"), { op: "merge", document_id: mergeDoc[0], at: mergeAt === "end" ? pages + 1 : page + 1 }, () => setMergeDoc([]))}>
                {t("editor.merge")}</button>
              <label className="small">{t("editor.splitLabel")}
                <input value={ranges} onChange={(e) => setRanges(e.target.value)} placeholder="1-3, 4-6" data-testid="split-ranges" /></label>
              <button className="btn small" type="button" disabled={!can("split") || !ranges.trim() || !!busy} data-testid="op-split" onClick={() => void split()}>{t("editor.split")}</button>
            </div>
            <div className="stack">
              <h3>{t("editor.changes")}</h3>
              {!sess.history.length && <p className="muted small" data-testid="editor-no-changes">{t("editor.noChanges")}</p>}
              <ol className="small" data-testid="editor-history">{sess.history.map((h, i) => <li key={i}>{h}</li>)}</ol>
              <button className="btn small" type="button" disabled={!sess.can_undo || !!busy} onClick={() => void run(t("editor.undo"), () => api.editorUndo(sess.id))} data-testid="op-undo">↶ {t("editor.undo")}</button>
            </div>
            <div className="stack">
              <h3>{t("editor.validation")}</h3>
              <button className="btn small" type="button" disabled={!sess.modified || !!busy} onClick={() => void validate()} data-testid="op-validate">{t("editor.validate")}</button>
              {report && (
                <div data-testid="validation-report" data-passed={report.passed ? "true" : "false"}>
                  <div className={`badge ${report.passed ? "badge-ok" : "badge-error"}`}>{report.passed ? t("editor.valOk") : t("editor.valKo")}</div>
                  <div className="muted small">{t("editor.valSummary", { pages: report.visual.pages_compared, ms: report.duration_ms })}</div>
                  <ul className="checks small">
                    {report.checks.map((c, i) => <li key={i} className={c.ok ? "ok" : c.severity}>{c.ok ? "✓" : c.severity === "warning" ? "!" : "✗"} {c.name}: {c.detail}</li>)}
                  </ul>
                </div>
              )}
              <label className="small">{t("editor.description")}
                <textarea rows={2} maxLength={500} value={description} onChange={(e) => setDescription(e.target.value)} data-testid="commit-description"
                          placeholder={t("editor.descriptionPlaceholder")} /></label>
              <label className="small"><input type="checkbox" checked={confirmed} disabled={!report?.passed} onChange={(e) => setConfirmed(e.target.checked)} data-testid="commit-confirm" /> {t("editor.confirm")}</label>
              <button className="btn primary" type="button" disabled={!report?.passed || !confirmed || !!busy} onClick={() => void commit()} data-testid="op-commit">
                💾 {t("editor.save")}</button>
              <a className="btn small" href={draftUrl(sess.id, rev)} download="borrador.pdf" data-testid="editor-download">{t("editor.downloadDraft")}</a>
              <button className="btn small danger" type="button" onClick={() => void discard()} data-testid="op-discard">{t("editor.discard")}</button>
            </div>
          </aside>
        </div>
      )}
      {!sess && !error && <p className="muted"><span className="spinner" /> {t("editor.opening")}</p>}
    </section>
  );
}
