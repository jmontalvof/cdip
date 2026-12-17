// My documents, attachment of files of every accepted format (resumable, cancellable) and version history.
import { useCallback, useEffect, useRef, useState } from "react";
import { api, contentUrl, uploadFile, ApiError, type UploadHandle } from "../api";
import { t } from "../i18n";
import { acceptList, authorLabel, formatBytes, formatDate, formatOfName, isPdf, PDF_MEDIA, processingLabel, processingPercent,
  routeHash, shortHash } from "../logic";
import type { Doc, FileFormat, Processing, Version } from "../types";
import { useDocuments } from "./Common";
import { Notice, Progress } from "./Shell";

const REPROCESS_EVENT = "cdip:reprocess";

export function useProcessing(ids: string[], intervalMs = 3000): Record<string, Processing | null> {
  const [state, setState] = useState<Record<string, Processing | null>>({});
  const key = ids.join(",");
  const [round, setRound] = useState(0);
  useEffect(() => {  // a retried or cancelled job changes state again: poll again
    const again = () => setRound((r) => r + 1);
    window.addEventListener(REPROCESS_EVENT, again);
    return () => window.removeEventListener(REPROCESS_EVENT, again);
  }, []);
  useEffect(() => {
    let stop = false;
    let timer: number | undefined;
    const tick = async () => {
      const list = key ? key.split(",") : [];
      const res = await Promise.all(list.map((id) => api.processing(id).catch(() => null)));
      if (stop) return;
      const next: Record<string, Processing | null> = {};
      list.forEach((id, i) => { next[id] = res[i]; });
      setState(next);
      if (res.some((p) => !p || !["ready", "error", "cancelled"].includes(p.status))) timer = window.setTimeout(tick, intervalMs);
    };
    void tick();
    return () => { stop = true; if (timer) window.clearTimeout(timer); };
  }, [key, intervalMs, round]);
  return state;
}

export function StatusBadge({ p }: { p: Processing | null | undefined }) {
  const l = processingLabel(p);
  return (
    <span className={`badge badge-${l.tone}`} data-testid="processing-status" data-status={p?.status ?? "unknown"}>
      {l.tone === "busy" && <span className="spinner" />} {t(l.key)}{l.tone === "busy" ? ` ${processingPercent(p)} %` : ""}
    </span>
  );
}

export function DocumentsView({ navigate }: { navigate: (h: string) => void }) {
  const { docs, loading, error, reload } = useDocuments();
  const [filter, setFilter] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const shown = docs.filter((d) => d.title.toLowerCase().includes(filter.toLowerCase()));
  const proc = useProcessing(shown.slice(0, 50).map((d) => d.id));
  const remove = async (d: Doc) => {
    if (!window.confirm(t("docs.confirmDelete", { title: d.title }))) return;
    try { await api.remove(d.id); setMsg(t("docs.deleted")); await reload(); } catch (e) { setMsg((e as Error).message); }
  };
  return (
    <section className="page" data-testid="view-documentos">
      <header className="page-head">
        <h1>{t("menu.documents")}</h1>
        <input className="search" placeholder={t("docs.filter")} value={filter} onChange={(e) => setFilter(e.target.value)} data-testid="docs-filter" />
        <button className="btn primary" type="button" onClick={() => navigate(routeHash("cargar"))} data-testid="docs-upload">⬆ {t("menu.upload")}</button>
      </header>
      {error && <Notice kind="error">{error}</Notice>}
      {msg && <Notice>{msg}</Notice>}
      {loading && <p className="muted">{t("common.loading")}</p>}
      {!loading && !shown.length && <p className="muted" data-testid="docs-empty">{t("docs.empty")}</p>}
      <div className="table-wrap">
        <table className="table" data-testid="docs-table">
          <thead><tr><th>{t("docs.title")}</th><th>{t("docs.version")}</th><th>{t("docs.pages")}</th><th>{t("docs.size")}</th>
            <th>{t("docs.updated")}</th><th>{t("docs.status")}</th><th>{t("docs.actions")}</th></tr></thead>
          <tbody>
            {shown.map((d) => (
              <tr key={d.id} data-testid="doc-row" data-doc-id={d.id}>
                <td><a href={routeHash("visor", d.id)} onClick={(e) => { e.preventDefault(); navigate(routeHash("visor", d.id)); }}><strong>{d.title}</strong></a>
                  <div className="muted small">{d.current?.original_filename}</div></td>
                <td>v{d.current_version}</td>
                <td>{d.current?.page_count ?? "—"}</td>
                <td>{formatBytes(d.current?.size_bytes)}</td>
                <td>{formatDate(d.updated_at)}</td>
                <td><StatusBadge p={proc[d.id]} /></td>
                <td className="actions">
                  <button className="btn small" type="button" data-testid="doc-view" onClick={() => navigate(routeHash("visor", d.id))}>{t("docs.view")}</button>
                  {isPdf(d) && <button className="btn small" type="button" data-testid="doc-edit" onClick={() => navigate(routeHash("editor", d.id))}>{t("docs.edit")}</button>}
                  <button className="btn small" type="button" data-testid="doc-versions" onClick={() => navigate(routeHash("versiones", d.id))}>{t("docs.versions")}</button>
                  <button className="btn small" type="button" data-testid="doc-ask" onClick={() => navigate(routeHash("chat", null, { docs: d.id }))}>{t("docs.ask")}</button>
                  <a className="btn small" href={contentUrl(d.id, d.current_version)} download data-testid="doc-download">{t("docs.download")}</a>
                  <button className="btn small danger" type="button" data-testid="doc-delete" onClick={() => void remove(d)}>{t("common.delete")}</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

export interface UploadItem {
  key: string; file: File; progress: number; state: "queued" | "uploading" | "done" | "error" | "cancelled";
  session?: string; error?: string; doc?: Doc;
}

/** Accepted formats and optional size limit, as configured by the administrator (no fixed limit by default). */
export function useFileRules(): { formats: FileFormat[]; maxBytes: number | null } {
  const [rules, setRules] = useState<{ formats: FileFormat[]; maxBytes: number | null }>({ formats: [], maxBytes: null });
  useEffect(() => {
    api.filesConfig().then((c) => setRules({ formats: c.formats ?? [], maxBytes: c.max_document_bytes })).catch(() => undefined);
  }, []);
  return rules;
}

/** Attachment queue shared by «Adjuntar archivos» and the chat: browser-side checks, real upload progress, at most 2 at
 *  a time, cancellable and resumable. `onStored` runs once per document stored in the repository. */
export function useUploadQueue(onStored?: (doc: Doc) => void) {
  const [items, setItems] = useState<UploadItem[]>([]);
  const { formats, maxBytes } = useFileRules();
  const handles = useRef(new Map<string, UploadHandle>());
  const stored = useRef(onStored);
  stored.current = onStored;
  const update = (key: string, patch: Partial<UploadItem>) => setItems((list) => list.map((x) => (x.key === key ? { ...x, ...patch } : x)));

  const start = useCallback((item: UploadItem) => {
    update(item.key, { state: "uploading", error: undefined });
    const handle = uploadFile(item.file, { title: item.file.name.replace(/\.[^.]+$/, ""), sessionId: item.session },
      (f) => update(item.key, { progress: f * 100 }), (id) => update(item.key, { session: id }));
    handles.current.set(item.key, handle);
    handle.promise.then((doc) => { update(item.key, { state: "done", doc, progress: 100 }); stored.current?.(doc); })
      .catch((e) => update(item.key, e instanceof ApiError && e.code === "aborted" ? { state: "cancelled" }
        : { state: "error", error: e instanceof ApiError ? e.message : t("error.generic") }))
      .finally(() => handles.current.delete(item.key));
  }, []);

  const add = (files: FileList | File[]) => {
    const next: UploadItem[] = [];
    for (const f of Array.from(files)) {
      const key = `${f.name}-${f.size}-${Math.random().toString(36).slice(2)}`;
      let error: string | undefined;
      if (formats.length && !formatOfName(f.name, formats)) error = t("upload.badFormat", { formats: formats.map((x) => x.label).join(", ") });
      else if (maxBytes && f.size > maxBytes) error = t("upload.tooBig", { max: formatBytes(maxBytes) });
      else if (f.size === 0) error = t("upload.empty");
      next.push({ key, file: f, progress: 0, state: error ? "error" : "queued", error });
    }
    setItems((l) => [...l, ...next]);
  };
  const cancel = (key: string) => {
    const handle = handles.current.get(key);
    if (handle) handle.abort(); else update(key, { state: "cancelled" });
  };
  /** A failed upload resumes from what the server already has. */
  const retry = (key: string) => update(key, { state: "queued", error: undefined });
  useEffect(() => {
    const active = items.filter((x) => x.state === "uploading").length;
    items.filter((x) => x.state === "queued").slice(0, Math.max(0, 2 - active)).forEach(start);
  }, [items, start]);
  return { items, add, cancel, retry, formats, maxBytes, accept: acceptList(formats) };
}

/** Upload controls of one item: cancel while it is being sent, retry/resume when it failed or was cancelled. */
export function UploadActions({ item, cancel, retry }: { item: UploadItem; cancel: (k: string) => void; retry: (k: string) => void }) {
  if (item.state === "queued" || item.state === "uploading")
    return <button className="btn small danger" type="button" data-testid="upload-cancel" onClick={() => cancel(item.key)}>{t("upload.cancel")}</button>;
  if (item.state === "cancelled" || (item.state === "error" && item.session))
    return <button className="btn small" type="button" data-testid="upload-retry" onClick={() => retry(item.key)}>{t("upload.retry")}</button>;
  return null;
}

/** Real progress of one document: upload (bytes sent) → extraction (pages or parts) → search index (fragments), with
 *  cancellation of a running processing and retry after a cancellation or an error. */
export function ProcessingSteps({ item, p }: { item: UploadItem; p: Processing | null | undefined }) {
  const [problem, setProblem] = useState<string | null>(null);
  const ex = p?.stages.extraction, ix = p?.stages.index;
  const pdf = /\.pdf$/i.test(item.file.name);
  const steps: { id: string; label: string; status: string; value: number; detail?: string }[] = [
    { id: "upload", label: t("upload.stepUpload"), status: item.state === "done" ? "done" : item.state === "error" ? "error"
      : item.state === "cancelled" ? "cancelled" : "running", value: item.progress,
      detail: t("upload.bytes", { done: formatBytes(Math.round(item.file.size * item.progress / 100)), total: formatBytes(item.file.size) }) },
    { id: "extraction", label: t("upload.stepExtraction"), status: ex?.status ?? "pending", value: ex?.progress ?? 0,
      detail: ex?.total ? t(pdf ? "upload.pages" : "upload.parts", { done: ex.done ?? 0, total: ex.total }) : undefined },
    { id: "index", label: t("upload.stepIndex"), status: ix?.status ?? "pending", value: ix?.status === "done" ? 100 : (ix?.progress ?? 0),
      detail: ix?.total ? t("upload.fragments", { done: ix.status === "done" ? ix.total : (ix.done ?? 0), total: ix.total }) : undefined },
  ];
  const run = async (action: () => Promise<unknown>) => {
    try { await action(); setProblem(null); window.dispatchEvent(new Event(REPROCESS_EVENT)); } catch (e) { setProblem((e as Error).message); }
  };
  const running = item.state === "done" && p && (p.status === "processing" || p.status === "indexing");
  const stopped = item.state === "done" && p && (p.status === "cancelled" || p.status === "error");
  return (
    <>
      <ol className="steps" data-testid="processing-steps">
        {steps.map((s) => {
          const tone = s.status === "done" ? "ok" : s.status === "error" || s.status === "cancelled" ? "error"
            : s.status === "pending" || s.status === "queued" ? "wait" : "busy";
          return (
            <li key={s.id} className={`step step-${tone}`} data-testid={`step-${s.id}`} data-status={tone} data-value={Math.round(s.value)}>
              <span className="step-label">{tone === "ok" ? "✓" : tone === "error" ? "✗" : tone === "busy" ? <span className="spinner" /> : "○"} {s.label}</span>
              <Progress value={s.value} />
              <span className="muted small">{tone === "ok" ? t("upload.stepDone") : tone === "wait" ? t("upload.stepWaiting")
                : s.status === "cancelled" ? t("processing.cancelled") : tone === "error" ? t("processing.error")
                : `${Math.round(s.value)} %`}{s.detail ? ` · ${s.detail}` : ""}</span>
            </li>
          );
        })}
      </ol>
      {running && <button className="btn small" type="button" data-testid="processing-cancel"
                          onClick={() => void run(() => api.cancelProcessing(p.document_id, p.version))}>{t("processing.cancel")}</button>}
      {stopped && <button className="btn small" type="button" data-testid="processing-retry"
                          onClick={() => void run(() => (ex?.status === "done" ? api.reindex(p.document_id)
                            : api.retryProcessing(p.document_id, p.version)))}>{t("processing.retry")}</button>}
      {problem && <div className="text-error small">{problem}</div>}
    </>
  );
}

export function UploadView({ navigate }: { navigate: (h: string) => void }) {
  const { items, add, cancel, retry, formats, maxBytes, accept } = useUploadQueue();
  const [drag, setDrag] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const proc = useProcessing(items.filter((i) => i.doc).map((i) => i.doc!.id));
  const names = formats.map((f) => f.label).join(", ");

  return (
    <section className="page" data-testid="view-cargar">
      <header className="page-head"><h1>{t("menu.upload")}</h1></header>
      <div className={`dropzone ${drag ? "drag" : ""}`} data-testid="dropzone"
           onDragOver={(e) => { e.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)}
           onDrop={(e) => { e.preventDefault(); setDrag(false); add(e.dataTransfer.files); }}
           onClick={() => inputRef.current?.click()} role="button" tabIndex={0}
           onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") inputRef.current?.click(); }}>
        <div className="drop-icon">⬆</div>
        <strong>{t("upload.drop")}</strong>
        <div className="muted small" data-testid="upload-hint">
          {t("upload.hint", { formats: names || "…" })} {maxBytes ? t("upload.hintMax", { max: formatBytes(maxBytes) }) : t("upload.hintNoMax")}
        </div>
        <input ref={inputRef} type="file" accept={accept} multiple hidden data-testid="upload-input"
               onChange={(e) => { if (e.target.files) add(e.target.files); e.target.value = ""; }} />
      </div>
      <ul className="list uploads" data-testid="upload-list">
        {items.map((it) => (
          <li key={it.key} className="list-row upload-row" data-testid="upload-item" data-state={it.state}>
            <div className="grow">
              <strong>{it.file.name}</strong> <span className="muted small">{formatBytes(it.file.size)}</span>
              {it.state === "error" && <div className="text-error small" data-testid="upload-error">{it.error}</div>}
              {it.state === "cancelled" && <div className="muted small">{t("upload.cancelled")}</div>}
              {(it.state !== "error" || it.progress > 0) && (
                <div className="small">
                  {it.doc && <>{t("upload.stored")} <StatusBadge p={proc[it.doc.id]} /></>}
                  <ProcessingSteps item={it} p={it.doc ? proc[it.doc.id] : null} />
                </div>
              )}
            </div>
            <div className="actions">
              <UploadActions item={it} cancel={cancel} retry={retry} />
              {it.doc && <button className="btn small" type="button" onClick={() => navigate(routeHash("visor", it.doc!.id))}>{t("docs.view")}</button>}
              {it.doc && <button className="btn small" type="button" disabled={proc[it.doc.id]?.status !== "ready"}
                                 onClick={() => navigate(routeHash("chat", null, { docs: it.doc!.id }))}>{t("docs.ask")}</button>}
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}

export function VersionsView({ docId, navigate }: { docId: string | null; navigate: (h: string) => void }) {
  const { docs } = useDocuments();
  const [doc, setDoc] = useState<Doc | null>(null);
  const [versions, setVersions] = useState<Version[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [upload, setUpload] = useState<{ progress: number } | null>(null);
  const [desc, setDesc] = useState("");
  const fileRef = useRef<HTMLInputElement>(null);
  const proc = useProcessing(docId ? [docId] : [], 3000);
  const load = useCallback(async () => {
    if (!docId) return;
    try {
      const [d, v] = await Promise.all([api.document(docId), api.versions(docId)]);
      setDoc(d); setVersions([...v.items].sort((a, b) => b.version - a.version)); setError(null);
    } catch (e) { setError((e as Error).message); }
  }, [docId]);
  useEffect(() => { void load(); }, [load, proc[docId ?? ""]?.version]);
  if (!docId) {
    return (
      <section className="page" data-testid="view-versiones">
        <header className="page-head"><h1>{t("menu.versions")}</h1></header>
        <p className="muted">{t("versions.pick")}</p>
        <ul className="list">{docs.map((d) => (
          <li key={d.id} className="list-row"><a className="grow" href={routeHash("versiones", d.id)} data-testid="versions-pick"
            onClick={(e) => { e.preventDefault(); navigate(routeHash("versiones", d.id)); }}>{d.title}</a><span className="muted">v{d.current_version}</span></li>))}</ul>
      </section>
    );
  }
  const restore = async (v: number) => {
    if (!window.confirm(t("versions.confirmRestore", { v }))) return;
    try { await api.restore(docId, v); setMsg(t("versions.restored", { v })); await load(); } catch (e) { setMsg((e as Error).message); }
  };
  const uploadExternal = (file: File) => {
    setUpload({ progress: 0 });
    const { promise } = uploadFile(file, { documentId: docId, description: desc || t("versions.externalDefault"), external: true },
      (f) => setUpload({ progress: f * 100 }));
    promise.then(() => { setMsg(t("versions.uploaded")); setDesc(""); void load(); })
      .catch((e) => setMsg((e as Error).message)).finally(() => setUpload(null));
  };
  const p = proc[docId];
  return (
    <section className="page" data-testid="view-versiones" data-doc-id={docId}>
      <header className="page-head">
        <h1>{t("menu.versions")}: {doc?.title ?? "…"}</h1>
        {doc && isPdf(doc) && <button className="btn" type="button" onClick={() => navigate(routeHash("editor", docId))}>{t("docs.edit")}</button>}
      </header>
      {error && <Notice kind="error">{error}</Notice>}
      {msg && <Notice testId="versions-msg">{msg}</Notice>}
      <div className="card">
        <div className="row"><StatusBadge p={p} />
          <span className="muted small" data-testid="searchable-version">{p?.searchable_version
            ? t("versions.searchable", { v: p.searchable_version }) : t("versions.notSearchable")}</span></div>
      </div>
      <div className="table-wrap">
        <table className="table" data-testid="versions-table">
          <thead><tr><th>{t("versions.v")}</th><th>{t("versions.date")}</th><th>{t("versions.author")}</th><th>{t("versions.parent")}</th>
            <th>{t("versions.description")}</th><th>{t("versions.validation")}</th><th>SHA-256</th><th>{t("docs.size")}</th><th>{t("docs.actions")}</th></tr></thead>
          <tbody>
            {versions.map((v) => {
              const val = v.validation as { passed?: boolean | null; source?: string } | null;
              const vLabel = val?.source === "editor" ? (val.passed ? t("versions.valPassed") : t("versions.valFailed"))
                : val?.source === "external" ? t("versions.valExternal") : t("versions.valNone");
              return (
                <tr key={v.version} data-testid="version-row" data-version={v.version}>
                  <td><strong>v{v.version}</strong>{doc?.current_version === v.version && <span className="badge badge-ok">{t("versions.current")}</span>}</td>
                  <td>{formatDate(v.created_at)}</td>
                  <td>{authorLabel(v.created_by)}</td>
                  <td>{v.parent_version ? `v${v.parent_version}` : "—"}</td>
                  <td className="wrap" data-testid="version-description">{v.change_description || (v.version === 1 ? t("versions.initial") : "—")}</td>
                  <td data-testid="version-validation">{vLabel}</td>
                  <td><code title={v.sha256}>{shortHash(v.sha256)}</code></td>
                  <td>{formatBytes(v.size_bytes)}</td>
                  <td className="actions">
                    <button className="btn small" type="button" onClick={() => navigate(routeHash("visor", docId, { v: v.version }))}>{t("docs.view")}</button>
                    <a className="btn small" href={contentUrl(docId, v.version)} download data-testid="version-download">{t("docs.download")}</a>
                    {v.version > 1 && <button className="btn small" type="button" data-testid="version-compare"
                      onClick={() => navigate(routeHash("comparar", null, { a: `${docId}:${v.version - 1}`, b: `${docId}:${v.version}` }))}>{t("versions.comparePrev")}</button>}
                    {doc?.current_version !== v.version && <button className="btn small" type="button" data-testid="version-restore" onClick={() => void restore(v.version)}>{t("versions.restore")}</button>}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <div className="card">
        <h2>{t("versions.externalTitle")}</h2>
        <p className="muted small">{t("versions.externalHelp")}</p>
        <div className="row">
          <input className="grow" placeholder={t("versions.descriptionPlaceholder")} value={desc} maxLength={500} onChange={(e) => setDesc(e.target.value)} data-testid="external-description" />
          <button className="btn" type="button" disabled={!!upload} onClick={() => fileRef.current?.click()} data-testid="external-upload">{t("versions.externalButton")}</button>
          <input ref={fileRef} type="file" hidden data-testid="external-input"
                 accept={doc?.current && doc.current.media_type !== PDF_MEDIA ? `.${doc.current.original_filename.split(".").pop()}` : "application/pdf,.pdf"}
                 onChange={(e) => { const f = e.target.files?.[0]; if (f) uploadExternal(f); e.target.value = ""; }} />
        </div>
        {upload && <Progress value={upload.progress} />}
      </div>
    </section>
  );
}
