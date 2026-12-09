// My documents, multi-file upload with progress, and version history (restore, compare, external edits).
import { useCallback, useEffect, useRef, useState } from "react";
import { api, contentUrl, uploadPdf, ApiError } from "../api";
import { t } from "../i18n";
import { authorLabel, formatBytes, formatDate, processingLabel, processingPercent, routeHash, shortHash } from "../logic";
import type { Doc, Processing, Version } from "../types";
import { useDocuments } from "./Common";
import { Notice, Progress } from "./Shell";

export function useProcessing(ids: string[], intervalMs = 3000): Record<string, Processing | null> {
  const [state, setState] = useState<Record<string, Processing | null>>({});
  const key = ids.join(",");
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
      if (res.some((p) => !p || (p.status !== "ready" && p.status !== "error"))) timer = window.setTimeout(tick, intervalMs);
    };
    void tick();
    return () => { stop = true; if (timer) window.clearTimeout(timer); };
  }, [key, intervalMs]);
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
                  <button className="btn small" type="button" data-testid="doc-edit" onClick={() => navigate(routeHash("editor", d.id))}>{t("docs.edit")}</button>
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

export interface UploadItem { key: string; file: File; progress: number; state: "queued" | "uploading" | "done" | "error"; error?: string; doc?: Doc }

/** Upload queue shared by «Cargar PDF» and the chat: browser-side checks, real upload progress, at most 2 at a time
 *  (bounded load on the shared host). `onStored` runs once per document stored in the repository. */
export function useUploadQueue(onStored?: (doc: Doc) => void) {
  const [items, setItems] = useState<UploadItem[]>([]);
  const [maxBytes, setMaxBytes] = useState<number | null>(null);
  const stored = useRef(onStored);
  stored.current = onStored;
  useEffect(() => { api.filesConfig().then((c) => setMaxBytes(c.max_document_bytes)).catch(() => setMaxBytes(null)); }, []);
  const update = (key: string, patch: Partial<UploadItem>) => setItems((list) => list.map((x) => (x.key === key ? { ...x, ...patch } : x)));

  const start = useCallback((item: UploadItem) => {
    update(item.key, { state: "uploading" });
    const { promise } = uploadPdf(item.file, { title: item.file.name.replace(/\.pdf$/i, "") }, (f) => update(item.key, { progress: f * 100 }));
    promise.then((doc) => { update(item.key, { state: "done", doc, progress: 100 }); stored.current?.(doc); })
      .catch((e) => update(item.key, { state: "error", error: e instanceof ApiError ? e.message : t("error.generic") }));
  }, []);

  const add = (files: FileList | File[]) => {
    const next: UploadItem[] = [];
    for (const f of Array.from(files)) {
      const key = `${f.name}-${f.size}-${Math.random().toString(36).slice(2)}`;
      let error: string | undefined;
      if (!/\.pdf$/i.test(f.name) && f.type !== "application/pdf") error = t("upload.notPdf");
      else if (maxBytes && f.size > maxBytes) error = t("upload.tooBig", { max: formatBytes(maxBytes) });
      else if (f.size === 0) error = t("upload.empty");
      next.push({ key, file: f, progress: 0, state: error ? "error" : "queued", error });
    }
    setItems((l) => [...l, ...next]);
  };
  useEffect(() => {
    const active = items.filter((x) => x.state === "uploading").length;
    items.filter((x) => x.state === "queued").slice(0, Math.max(0, 2 - active)).forEach(start);
  }, [items, start]);
  return { items, add, maxBytes };
}

/** Real progress of one document: upload (bytes sent) → text extraction (pages) → search index (fragments). */
export function ProcessingSteps({ item, p }: { item: UploadItem; p: Processing | null | undefined }) {
  const ex = p?.stages.extraction, ix = p?.stages.index;
  const steps: { id: string; label: string; status: string; value: number; detail?: string }[] = [
    { id: "upload", label: t("upload.stepUpload"), status: item.state === "done" ? "done" : item.state === "error" ? "error" : "running",
      value: item.progress },
    { id: "extraction", label: t("upload.stepExtraction"), status: ex?.status ?? "pending", value: ex?.progress ?? 0,
      detail: ex?.total ? t("upload.pages", { done: ex.done ?? 0, total: ex.total }) : undefined },
    { id: "index", label: t("upload.stepIndex"), status: ix?.status ?? "pending", value: ix?.status === "done" ? 100 : (ix?.progress ?? 0),
      detail: ix?.total ? t("upload.fragments", { done: ix.status === "done" ? ix.total : (ix.done ?? 0), total: ix.total }) : undefined },
  ];
  return (
    <ol className="steps" data-testid="processing-steps">
      {steps.map((s) => {
        const tone = s.status === "done" ? "ok" : s.status === "error" ? "error" : s.status === "pending" || s.status === "queued" ? "wait" : "busy";
        return (
          <li key={s.id} className={`step step-${tone}`} data-testid={`step-${s.id}`} data-status={tone} data-value={Math.round(s.value)}>
            <span className="step-label">{tone === "ok" ? "✓" : tone === "error" ? "✗" : tone === "busy" ? <span className="spinner" /> : "○"} {s.label}</span>
            <Progress value={s.value} />
            <span className="muted small">{tone === "ok" ? t("upload.stepDone") : tone === "wait" ? t("upload.stepWaiting") : tone === "error"
              ? t("processing.error") : `${Math.round(s.value)} %`}{s.detail ? ` · ${s.detail}` : ""}</span>
          </li>
        );
      })}
    </ol>
  );
}

export function UploadView({ navigate }: { navigate: (h: string) => void }) {
  const { items, add, maxBytes } = useUploadQueue();
  const [drag, setDrag] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const proc = useProcessing(items.filter((i) => i.doc).map((i) => i.doc!.id));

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
        <div className="muted small">{t("upload.hint", { max: maxBytes ? formatBytes(maxBytes) : "—" })}</div>
        <input ref={inputRef} type="file" accept="application/pdf,.pdf" multiple hidden data-testid="upload-input"
               onChange={(e) => { if (e.target.files) add(e.target.files); e.target.value = ""; }} />
      </div>
      <ul className="list uploads" data-testid="upload-list">
        {items.map((it) => (
          <li key={it.key} className="list-row upload-row" data-testid="upload-item" data-state={it.state}>
            <div className="grow">
              <strong>{it.file.name}</strong> <span className="muted small">{formatBytes(it.file.size)}</span>
              {it.state === "error" ? <div className="text-error small" data-testid="upload-error">{it.error}</div> : (
                <div className="small">
                  {it.doc && <>{t("upload.stored")} <StatusBadge p={proc[it.doc.id]} /></>}
                  <ProcessingSteps item={it} p={it.doc ? proc[it.doc.id] : null} />
                </div>
              )}
            </div>
            {it.doc && (
              <div className="actions">
                <button className="btn small" type="button" onClick={() => navigate(routeHash("visor", it.doc!.id))}>{t("docs.view")}</button>
                <button className="btn small" type="button" disabled={proc[it.doc.id]?.status !== "ready"}
                        onClick={() => navigate(routeHash("chat", null, { docs: it.doc!.id }))}>{t("docs.ask")}</button>
              </div>
            )}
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
    const { promise } = uploadPdf(file, { documentId: docId, description: desc || t("versions.externalDefault"), external: true },
      (f) => setUpload({ progress: f * 100 }));
    promise.then(() => { setMsg(t("versions.uploaded")); setDesc(""); void load(); })
      .catch((e) => setMsg((e as Error).message)).finally(() => setUpload(null));
  };
  const p = proc[docId];
  return (
    <section className="page" data-testid="view-versiones" data-doc-id={docId}>
      <header className="page-head">
        <h1>{t("menu.versions")}: {doc?.title ?? "…"}</h1>
        <button className="btn" type="button" onClick={() => navigate(routeHash("editor", docId))}>{t("docs.edit")}</button>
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
          <input ref={fileRef} type="file" hidden accept="application/pdf,.pdf" data-testid="external-input"
                 onChange={(e) => { const f = e.target.files?.[0]; if (f) uploadExternal(f); e.target.value = ""; }} />
        </div>
        {upload && <Progress value={upload.progress} />}
      </div>
    </section>
  );
}
