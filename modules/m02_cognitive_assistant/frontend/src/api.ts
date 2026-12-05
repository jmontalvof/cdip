// Same-origin client for the portal backend. The browser never talks to any other service and never holds a token:
// the session lives in an HttpOnly cookie. State-changing requests carry X-CDIP-Request (CSRF protection).
import { t } from "./i18n";
import { b64urlJson } from "./logic";
import type {
  Conversation, DiffResult, Doc, DocPage, EditorSession, Models, PortalStatus, Processing, Rewrite, Session,
  StreamEvent, Task, ValidationReport, Version,
} from "./types";

const TIMEOUT_MS = 30000;
export const UNAUTHENTICATED_EVENT = "cdip:unauthenticated";

export class ApiError extends Error {
  constructor(message: string, readonly status: number, readonly code: string) { super(message); }
}

// crypto.randomUUID() exists only in secure contexts; getRandomValues works everywhere (lesson from M01).
export function correlationId(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return `ui-${Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("")}`;
}

async function failure(res: Response): Promise<ApiError> {
  let message = t("error.http", { status: res.status });
  let code = "http_error";
  try {
    const body = await res.json();
    if (body?.error?.message) message = String(body.error.message);
    if (body?.error?.code) code = String(body.error.code);
  } catch { /* not JSON */ }
  if (res.status === 401) window.dispatchEvent(new Event(UNAUTHENTICATED_EVENT));
  return new ApiError(message, res.status, code);
}

export async function request<T>(method: string, path: string, body?: unknown, timeoutMs = TIMEOUT_MS): Promise<T> {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  const headers: Record<string, string> = { "X-Correlation-ID": correlationId(), Accept: "application/json" };
  if (method !== "GET") headers["X-CDIP-Request"] = "1";
  if (body !== undefined) headers["Content-Type"] = "application/json";
  try {
    const res = await fetch(path, { method, headers, credentials: "same-origin", signal: ctrl.signal,
      body: body === undefined ? undefined : JSON.stringify(body) });
    if (!res.ok) throw await failure(res);
    if (res.status === 204) return undefined as T;
    return (await res.json()) as T;
  } catch (e) {
    if (e instanceof DOMException && e.name === "AbortError") throw new ApiError(t("error.timeout"), 0, "timeout");
    if (e instanceof TypeError) throw new ApiError(t("error.network"), 0, "network");
    throw e;
  } finally {
    clearTimeout(timer);
  }
}

const get = <T>(p: string) => request<T>("GET", p);
const post = <T>(p: string, b: unknown = {}, ms?: number) => request<T>("POST", p, b, ms);

export const contentUrl = (id: string, v: number) => `/api/v2/files/documents/${id}/versions/${v}/content`;
export const draftUrl = (sid: string, rev: number) => `/api/v2/editor/sessions/${sid}/draft.pdf?r=${rev}`;
export const originalUrl = (sid: string) => `/api/v2/editor/sessions/${sid}/original.pdf`;

export const api = {
  portal: () => get<PortalStatus>("/api/v1/portal"),
  session: () => get<Session>("/api/v2/session"),
  login: (username: string, password: string) => post<Session>("/api/v2/session/login", { username, password }),
  logout: () => post<{ logged_out: boolean }>("/api/v2/session/logout"),
  password: (current_password: string, new_password: string) => post("/api/v2/session/password", { current_password, new_password }),
  filesConfig: () => get<{ max_document_bytes: number; ingestion_allowed: boolean }>("/api/v2/files/config"),
  documents: (cursor?: string | null) => get<DocPage>(`/api/v2/files/documents?limit=100${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`),
  document: (id: string) => get<Doc>(`/api/v2/files/documents/${id}`),
  versions: (id: string) => get<{ items: Version[] }>(`/api/v2/files/documents/${id}/versions`),
  restore: (id: string, v: number) => post<Doc>(`/api/v2/files/documents/${id}/versions/${v}/restore`),
  rename: (id: string, title: string) => request<Doc>("PATCH", `/api/v2/files/documents/${id}`, { title }),
  remove: (id: string) => request<Doc>("DELETE", `/api/v2/files/documents/${id}`),
  processing: (id: string) => get<Processing>(`/api/v2/documents/${id}/processing`),
  pages: (id: string, v: number, page?: number) =>
    get<{ items: { page: number; text: string; lines: { text: string; bbox: number[] }[] }[] }>(
      `/api/v2/content/documents/${id}/versions/${v}/pages${page ? `?page=${page}` : ""}`),
  models: () => get<Models>("/api/v2/assistant/models"),
  conversations: () => get<{ items: Conversation[] }>("/api/v2/assistant/conversations"),
  conversation: (id: string) => get<Conversation>(`/api/v2/assistant/conversations/${id}`),
  createConversation: (title: string) => post<Conversation>("/api/v2/assistant/conversations", { title }),
  renameConversation: (id: string, title: string) => request<Conversation>("PATCH", `/api/v2/assistant/conversations/${id}`, { title }),
  deleteConversation: (id: string) => request<void>("DELETE", `/api/v2/assistant/conversations/${id}`),
  diff: (a: { document_id: string; version: number }, b: { document_id: string; version: number }) =>
    post<DiffResult>("/api/v2/assistant/compare/diff", { a, b }, 120000),
  rewrite: (text: string, instruction: string, model?: string) =>
    post<Rewrite>("/api/v2/assistant/assist/rewrite", { text, instruction, ...(model ? { model } : {}) }, 600000),
  // editor
  editorOpen: (document_id: string, version?: number) => post<EditorSession>("/api/v2/editor/sessions", { document_id, ...(version ? { version } : {}) }, 120000),
  editorGet: (sid: string) => get<EditorSession>(`/api/v2/editor/sessions/${sid}`),
  editorOp: (sid: string, op: Record<string, unknown>) => post<EditorSession>(`/api/v2/editor/sessions/${sid}/operations`, op, 120000),
  editorUndo: (sid: string) => post<EditorSession>(`/api/v2/editor/sessions/${sid}/undo`),
  editorValidate: (sid: string) => post<ValidationReport>(`/api/v2/editor/sessions/${sid}/validate`, {}, 300000),
  editorCommit: (sid: string, description: string) =>
    post<{ document: Doc }>(`/api/v2/editor/sessions/${sid}/commit`, { description, confirm: true }, 300000),
  editorSplit: (sid: string, ranges: [number, number][]) =>
    post<{ documents: { document: Doc; pages: number[] }[] }>(`/api/v2/editor/sessions/${sid}/split`, { ranges }, 300000),
  editorClose: (sid: string) => request<{ closed: boolean }>("DELETE", `/api/v2/editor/sessions/${sid}`),
};

/** NDJSON stream of an answer. Calls onEvent for every event; resolves when the stream ends. */
export async function ask(conversationId: string, content: string, task: Task, documentIds: string[], model: string | undefined,
                          onEvent: (e: StreamEvent) => void, signal?: AbortSignal): Promise<void> {
  const res = await fetch(`/api/v2/assistant/conversations/${conversationId}/messages`, {
    method: "POST", credentials: "same-origin", signal,
    headers: { "Content-Type": "application/json", "X-CDIP-Request": "1", "X-Correlation-ID": correlationId(), Accept: "application/x-ndjson" },
    body: JSON.stringify({ content, task, document_ids: documentIds, ...(model ? { model } : {}), stream: true }),
  });
  if (!res.ok || !res.body) throw await failure(res);
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let nl: number;
    while ((nl = buffer.indexOf("\n")) >= 0) {
      const line = buffer.slice(0, nl).trim();
      buffer = buffer.slice(nl + 1);
      if (line) onEvent(JSON.parse(line) as StreamEvent);
    }
  }
  if (buffer.trim()) onEvent(JSON.parse(buffer) as StreamEvent);
}

/** Upload a PDF (new document, or new version of `documentId`) with upload progress. */
export function uploadPdf(file: File, opts: { title?: string; documentId?: string; description?: string; external?: boolean },
                          onProgress: (fraction: number) => void): { promise: Promise<Doc>; abort: () => void } {
  const xhr = new XMLHttpRequest();
  const promise = new Promise<Doc>((resolve, reject) => {
    const url = opts.documentId ? `/api/v2/files/documents/${opts.documentId}/versions` : "/api/v2/files/documents";
    xhr.open("POST", url);
    xhr.setRequestHeader("Content-Type", "application/pdf");
    xhr.setRequestHeader("X-CDIP-Request", "1");
    xhr.setRequestHeader("X-Correlation-ID", correlationId());
    if (opts.documentId) {
      xhr.setRequestHeader("X-CDIP-Version-Metadata", b64urlJson({
        original_filename: file.name.slice(0, 255), change_description: (opts.description ?? "").slice(0, 500),
        validation: opts.external ? { source: "external", passed: null, note: "Versión editada fuera de la plataforma" } : {},
      }));
    } else {
      xhr.setRequestHeader("X-CDIP-Metadata", b64urlJson({ title: (opts.title || file.name).slice(0, 300), original_filename: file.name.slice(0, 255) }));
    }
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) onProgress(e.loaded / e.total); };
    xhr.onload = () => {
      let body: { error?: { message?: string; code?: string } } & Doc;
      try { body = JSON.parse(xhr.responseText); } catch { body = {} as typeof body; }
      if (xhr.status === 201) { onProgress(1); resolve(body); return; }
      if (xhr.status === 401) window.dispatchEvent(new Event(UNAUTHENTICATED_EVENT));
      reject(new ApiError(body?.error?.message ?? t("error.http", { status: xhr.status }), xhr.status, body?.error?.code ?? "http_error"));
    };
    xhr.onerror = () => reject(new ApiError(t("error.network"), 0, "network"));
    xhr.onabort = () => reject(new ApiError(t("upload.cancelled"), 0, "aborted"));
    xhr.send(file);
  });
  return { promise, abort: () => xhr.abort() };
}
