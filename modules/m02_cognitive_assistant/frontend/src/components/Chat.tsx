// Conversation view (ChatGPT-like): streaming answers grounded in the user's documents, with verifiable citations.
import { useEffect, useRef, useState } from "react";
import { api, ask, ApiError } from "../api";
import { t, type UiKey } from "../i18n";
import { conversationTitle, modelLabel, routeHash } from "../logic";
import type { Conversation, Message, Models, Source, Task } from "../types";
import { AnswerText, CitationList, DocPicker, SourcesPreview, useDocuments } from "./Common";
import { ProcessingSteps, UploadActions, useProcessing, useUploadQueue } from "./Documents";
import { Notice } from "./Shell";

export const TASKS: { id: Task; label: UiKey }[] = [
  { id: "answer", label: "task.answer" }, { id: "summary", label: "task.summary" }, { id: "extract", label: "task.extract" },
  { id: "compare", label: "task.compare" }, { id: "report", label: "task.report" },
];

// Unsent work of a conversation (question, selected documents, task) survives leaving the view or reloading the tab.
interface Draft { input: string; scope: string[]; task: Task }
const draftKey = (id: string | null) => `cdip.portal.draft.${id ?? "new"}`;
const drafts = {
  get: (id: string | null): Partial<Draft> => { try { return JSON.parse(window.sessionStorage.getItem(draftKey(id)) ?? "{}"); } catch { return {}; } },
  set: (id: string | null, d: Draft) => { try { window.sessionStorage.setItem(draftKey(id), JSON.stringify(d)); } catch { /* private mode */ } },
  clear: (id: string | null) => { try { window.sessionStorage.removeItem(draftKey(id)); } catch { /* private mode */ } },
};

export function useModels(): Models | null {
  const [models, setModels] = useState<Models | null>(null);
  useEffect(() => { api.models().then(setModels).catch(() => setModels(null)); }, []);
  return models;
}

export function ChatView({ conversationId, initialDocs, onConversationsChanged, defaultModel }: {
  conversationId: string | null; initialDocs: string[]; onConversationsChanged: () => void;
  defaultModel: string | null;
}) {
  const { docs, loading: docsLoading, reload: reloadDocs } = useDocuments();
  const models = useModels();
  const [draft] = useState(() => drafts.get(conversationId));
  const [conv, setConv] = useState<Conversation | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState(draft.input ?? "");
  const [task, setTask] = useState<Task>(draft.task ?? "answer");
  const [model, setModel] = useState<string>("");
  const [scope, setScope] = useState<string[]>(initialDocs.length ? initialDocs : (draft.scope ?? []));
  const [showScope, setShowScope] = useState(scope.length > 0);
  const fileRef = useRef<HTMLInputElement>(null);
  // PDFs attached from the chat: uploaded here (the conversation stays open) and added to the selection when stored.
  const uploads = useUploadQueue((doc) => { setScope((s) => (s.includes(doc.id) ? s : [...s, doc.id])); setShowScope(true); void reloadDocs(); });
  const proc = useProcessing(scope);
  const [busy, setBusy] = useState(false);
  const [stage, setStage] = useState<string | null>(null);
  const [partial, setPartial] = useState("");
  const [sources, setSources] = useState<Source[]>([]);
  const [error, setError] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const endRef = useRef<HTMLDivElement>(null);

  useEffect(() => { if (models && !model) setModel(defaultModel && models.items.some((m) => m.name === defaultModel) ? defaultModel : models.default); }, [models, model, defaultModel]);
  useEffect(() => {
    setError(null);
    if (!conversationId) { setConv(null); setMessages([]); return; }
    if (conv?.id === conversationId) return;
    api.conversation(conversationId).then((c) => {
      setConv(c); setMessages(c.messages ?? []);
      // Reopened conversation: keep asking over the documents of its last question (unless a draft says otherwise).
      if (!initialDocs.length && draft.scope === undefined) {
        const last = [...(c.messages ?? [])].reverse().find((m) => m.role === "user");
        if (last?.document_ids?.length) { setScope(last.document_ids); setShowScope(true); }
      }
    }).catch((e) => setError((e as Error).message));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [conversationId]);
  useEffect(() => { endRef.current?.scrollIntoView?.({ block: "end" }); }, [messages, partial]);
  useEffect(() => { drafts.set(conv?.id ?? conversationId, { input, scope, task }); }, [conv?.id, conversationId, input, scope, task]);
  // Documents deleted meanwhile are dropped from the selection (the picker only lists existing documents).
  useEffect(() => { if (!docsLoading) setScope((s) => s.filter((id) => docs.some((d) => d.id === id))); }, [docs, docsLoading]);

  const stopped = (s: string) => s === "error" || s === "cancelled";
  const pending = scope.filter((id) => proc[id] && proc[id]!.status !== "ready" && !stopped(proc[id]!.status));
  const failed = scope.filter((id) => proc[id] && stopped(proc[id]!.status));
  const blocked = pending.length > 0 || failed.length > 0 || uploads.items.some((i) => i.state === "queued" || i.state === "uploading");

  const send = async () => {
    const q = input.trim();
    if (!q || busy || blocked) return;
    setBusy(true); setError(null); setPartial(""); setSources([]); setStage(t("chat.sending"));
    try {
      let c = conv;
      if (!c) {
        c = await api.createConversation(conversationTitle(q));
        drafts.clear(null);
        setConv(c);
        onConversationsChanged();
        window.history.replaceState(null, "", routeHash("chat", c.id));
      }
      const now = new Date().toISOString();
      setMessages((m) => [...m, { id: `local-${now}`, role: "user", task, content: q, citations: [], status: "ok", created_at: now }]);
      setInput("");
      const ctrl = new AbortController();
      abortRef.current = ctrl;
      let final: Message | null = null;
      await ask(c.id, q, task, scope, model || undefined, (ev) => {
        if (ev.type === "status") setStage(ev.stage);
        else if (ev.type === "sources") setSources(ev.sources);
        else if (ev.type === "token") { setStage(null); setPartial((p) => p + ev.text); }
        else if (ev.type === "done") final = ev.message;
        else if (ev.type === "error") setError(ev.message);
      }, ctrl.signal);
      if (final) setMessages((m) => [...m, final!]);
      onConversationsChanged();
    } catch (e) {
      if ((e as Error).name === "AbortError") setError(t("chat.stopped"));
      else setError(e instanceof ApiError ? e.message : t("error.generic"));
    } finally {
      setBusy(false); setStage(null); setPartial(""); abortRef.current = null;
    }
  };

  const empty = !messages.length && !busy;
  return (
    <section className="chat" data-testid="view-chat" data-conversation={conv?.id ?? ""}>
      <div className="chat-scroll">
        {empty && (
          <div className="chat-empty" data-testid="chat-empty">
            <h1>{t("chat.hello")}</h1>
            <p className="muted">{t("chat.intro")}</p>
            {docs.length === 0 && !uploads.items.length && <p><a href={routeHash("cargar")} data-testid="chat-upload-first"
              onClick={(e) => { e.preventDefault(); fileRef.current?.click(); }}>{t("chat.uploadFirst")}</a></p>}
          </div>
        )}
        {messages.map((m) => (
          <div key={m.id} className={`msg msg-${m.role}`} data-testid={`message-${m.role}`} data-status={m.status}>
            {m.role === "user" ? <div className="bubble">{m.content}</div> : (
              <div className="bubble assistant">
                <AnswerText text={m.content} citations={m.citations ?? []} />
                <CitationList citations={m.citations ?? []} />
                {m.role === "assistant" && m.status === "ok" && m.grounded === false && (
                  <div className="muted small">{t("chat.ungrounded")}</div>)}
              </div>
            )}
          </div>
        ))}
        {busy && (
          <div className="msg msg-assistant" data-testid="message-streaming">
            <div className="bubble assistant">
              {stage && <div className="stage muted" data-testid="chat-stage"><span className="spinner" /> {stage}</div>}
              <SourcesPreview sources={sources} />
              {partial && <AnswerText text={partial} citations={[]} testId="answer-partial" />}
            </div>
          </div>
        )}
        {error && <Notice kind="error" testId="chat-error">{error}</Notice>}
        <div ref={endRef} />
      </div>
      <div className="composer" data-testid="composer">
        {uploads.items.length > 0 && (
          <ul className="list uploads chat-uploads" data-testid="chat-uploads">
            {uploads.items.map((it) => (
              <li key={it.key} className="upload-row" data-testid="chat-upload-item" data-state={it.state}
                  data-processing={it.doc ? proc[it.doc.id]?.status ?? "unknown" : "uploading"}>
                <strong>{it.file.name}</strong>
                {it.state === "error" ? <div className="text-error small" data-testid="upload-error">{it.error}</div>
                  : <ProcessingSteps item={it} p={it.doc ? proc[it.doc.id] : null} />}
                <UploadActions item={it} cancel={uploads.cancel} retry={uploads.retry} />
              </li>))}
          </ul>
        )}
        {pending.length > 0 && <Notice kind="warn" testId="chat-waiting">{t("chat.waitingDocs", { n: pending.length })}</Notice>}
        {failed.length > 0 && <Notice kind="error" testId="chat-doc-failed">{t("chat.docFailed")}</Notice>}
        {showScope && (
          <div className="scope">
            <div className="small muted">{scope.length ? t("chat.scopeSome", { n: scope.length }) : t("chat.scopeAll")}</div>
            <DocPicker docs={docs} selected={scope} onChange={setScope} />
          </div>
        )}
        <div className="composer-row">
          <textarea data-testid="chat-input" rows={2} maxLength={4000} value={input} placeholder={t("chat.placeholder")}
                    onChange={(e) => setInput(e.target.value)}
                    onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); void send(); } }} />
          {busy ? <button type="button" className="btn" data-testid="chat-stop" onClick={() => abortRef.current?.abort()}>{t("chat.stop")}</button>
            : <button type="button" className="btn primary" data-testid="chat-send" disabled={!input.trim() || blocked} onClick={() => void send()}>{t("chat.send")}</button>}
        </div>
        <div className="composer-options">
          <label>{t("chat.task")}
            <select data-testid="chat-task" value={task} onChange={(e) => setTask(e.target.value as Task)}>
              {TASKS.map((x) => <option key={x.id} value={x.id}>{t(x.label)}</option>)}
            </select>
          </label>
          <label>{t("chat.model")}
            <select data-testid="chat-model" value={model} onChange={(e) => setModel(e.target.value)}>
              {(models?.items ?? []).map((m) => <option key={m.name} value={m.name} disabled={!m.available}>{modelLabel(m.label)}</option>)}
            </select>
          </label>
          <button type="button" className="btn ghost small" data-testid="chat-scope-toggle" onClick={() => setShowScope((s) => !s)}>
            📎 {scope.length ? t("chat.scopeSome", { n: scope.length }) : t("chat.chooseDocs")}
          </button>
          <button type="button" className="btn ghost small" data-testid="chat-attach" title={t("chat.attachHint")}
                  onClick={() => fileRef.current?.click()}>{t("chat.attach")}</button>
          <input ref={fileRef} type="file" accept={uploads.accept} multiple hidden data-testid="chat-attach-input"
                 onChange={(e) => { if (e.target.files) uploads.add(e.target.files); e.target.value = ""; }} />
        </div>
        <div className="muted small">{t("chat.disclaimer")}</div>
      </div>
    </section>
  );
}

export function HistoryView({ conversations, reload, navigate }: { conversations: Conversation[]; reload: () => void; navigate: (h: string) => void }) {
  const [filter, setFilter] = useState("");
  const [editing, setEditing] = useState<string | null>(null);
  const [title, setTitle] = useState("");
  const [error, setError] = useState<string | null>(null);
  const shown = conversations.filter((c) => c.title.toLowerCase().includes(filter.toLowerCase()));
  const act = async (fn: () => Promise<unknown>) => { try { await fn(); setError(null); reload(); } catch (e) { setError((e as Error).message); } };
  return (
    <section className="page" data-testid="view-historial">
      <header className="page-head"><h1>{t("menu.history")}</h1>
        <input className="search" placeholder={t("history.filter")} value={filter} onChange={(e) => setFilter(e.target.value)} data-testid="history-filter" /></header>
      {error && <Notice kind="error">{error}</Notice>}
      {!shown.length && <p className="muted" data-testid="history-empty">{t("history.empty")}</p>}
      <ul className="list">
        {shown.map((c) => (
          <li key={c.id} className="list-row" data-testid="history-item">
            {editing === c.id ? (
              <form className="row grow" onSubmit={(e) => { e.preventDefault(); void act(() => api.renameConversation(c.id, title.trim() || c.title)); setEditing(null); }}>
                <input value={title} onChange={(e) => setTitle(e.target.value)} maxLength={120} autoFocus data-testid="history-rename-input" />
                <button className="btn small primary" type="submit">{t("common.save")}</button>
                <button className="btn small" type="button" onClick={() => setEditing(null)}>{t("common.cancel")}</button>
              </form>
            ) : (
              <>
                <a className="grow" href={routeHash("chat", c.id)} onClick={(e) => { e.preventDefault(); navigate(routeHash("chat", c.id)); }}>
                  <strong>{c.title}</strong><div className="muted small">{new Date(c.updated_at).toLocaleString("es-ES", { hour12: false })}</div></a>
                <button className="btn small ghost" type="button" data-testid="history-rename" onClick={() => { setEditing(c.id); setTitle(c.title); }}>{t("common.rename")}</button>
                <button className="btn small danger" type="button" data-testid="history-delete"
                        onClick={() => { if (window.confirm(t("history.confirmDelete"))) void act(() => api.deleteConversation(c.id)); }}>{t("common.delete")}</button>
              </>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
