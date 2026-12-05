// Compare documents/versions, generate reports, and personal settings.
import { useEffect, useState } from "react";
import { api, ask, ApiError } from "../api";
import { t, type UiKey } from "../i18n";
import { conversationTitle, modelLabel, reportMarkdown, routeHash, THEMES, type ThemeId } from "../logic";
import type { Citation, Conversation, DiffResult, Message, Models, Session, Task, Version } from "../types";
import { AnswerText, CitationList, DocPicker, useDocuments } from "./Common";
import { Notice } from "./Shell";

function VersionSelect({ docs, value, onChange, testId }: {
  docs: { id: string; title: string }[]; value: { id: string; v: number } | null; onChange: (v: { id: string; v: number } | null) => void; testId: string;
}) {
  const [versions, setVersions] = useState<Version[]>([]);
  useEffect(() => {
    if (!value?.id) { setVersions([]); return; }
    api.versions(value.id).then((r) => setVersions([...r.items].sort((a, b) => b.version - a.version))).catch(() => setVersions([]));
  }, [value?.id]);
  return (
    <div className="row" data-testid={testId}>
      <select value={value?.id ?? ""} data-testid={`${testId}-doc`} onChange={(e) => onChange(e.target.value ? { id: e.target.value, v: 0 } : null)}>
        <option value="">{t("compare.chooseDoc")}</option>
        {docs.map((d) => <option key={d.id} value={d.id}>{d.title}</option>)}
      </select>
      <select value={value?.v ?? 0} data-testid={`${testId}-version`} disabled={!value?.id}
              onChange={(e) => value && onChange({ id: value.id, v: Number(e.target.value) })}>
        <option value={0}>{t("compare.currentVersion")}</option>
        {versions.map((v) => <option key={v.version} value={v.version}>{t("viewer.versionN", { v: v.version })}</option>)}
      </select>
    </div>
  );
}

/** Mode chosen by the user in Configuración (same key as the chat). */
function preferredModel(): string | undefined {
  try { return window.localStorage.getItem("cdip.portal.model") || undefined; } catch { return undefined; }
}

function parseRef(s: string | undefined): { id: string; v: number } | null {
  const m = s ? /^([0-9a-fA-F-]{36}):(\d+)$/.exec(s) : null;
  return m ? { id: m[1], v: Number(m[2]) } : null;
}

export function CompareView({ params, navigate }: { params: Record<string, string>; navigate: (h: string) => void }) {
  const { docs } = useDocuments();
  const [a, setA] = useState(parseRef(params.a));
  const [b, setB] = useState(parseRef(params.b));
  const [result, setResult] = useState<DiffResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [ai, setAi] = useState<{ text: string; citations: Citation[]; streaming: boolean } | null>(null);
  useEffect(() => { setA(parseRef(params.a)); setB(parseRef(params.b)); setResult(null); }, [params.a, params.b]);

  const resolve = async (r: { id: string; v: number }) => (r.v ? r.v : (await api.document(r.id)).current_version);
  const compare = async () => {
    if (!a || !b) return;
    setBusy(true); setError(null); setResult(null); setAi(null);
    try {
      setResult(await api.diff({ document_id: a.id, version: await resolve(a) }, { document_id: b.id, version: await resolve(b) }));
    } catch (e) {
      setError(e instanceof ApiError && e.code === "document_not_ready" ? t("compare.notReady") : (e as Error).message);
    } finally { setBusy(false); }
  };
  const explain = async () => {
    if (!result) return;
    setAi({ text: "", citations: [], streaming: true }); setError(null);
    try {
      const conv = await api.createConversation(conversationTitle(`${result.a.title} ↔ ${result.b.title}`, `${t("compare.convPrefix")}: `));
      const ids = Array.from(new Set([result.a.document_id, result.b.document_id]));
      let final: Message | null = null;
      await ask(conv.id, t("compare.aiPrompt"), "compare", ids, preferredModel(), (ev) => {
        if (ev.type === "token") setAi((x) => x && { ...x, text: x.text + ev.text });
        else if (ev.type === "done") final = ev.message;
        else if (ev.type === "error") setError(ev.message);
      });
      const f = final as Message | null;
      setAi({ text: f?.content ?? "", citations: f?.citations ?? [], streaming: false });
    } catch (e) { setError((e as Error).message); setAi(null); }
  };
  return (
    <section className="page" data-testid="view-comparar">
      <header className="page-head"><h1>{t("menu.compare")}</h1></header>
      <div className="card stack">
        <label className="small">{t("compare.a")}</label><VersionSelect docs={docs} value={a} onChange={setA} testId="compare-a" />
        <label className="small">{t("compare.b")}</label><VersionSelect docs={docs} value={b} onChange={setB} testId="compare-b" />
        <div className="row">
          <button className="btn primary" type="button" disabled={!a || !b || busy} onClick={() => void compare()} data-testid="compare-run">{busy ? t("common.loading") : t("compare.run")}</button>
        </div>
      </div>
      {error && <Notice kind="error" testId="compare-error">{error}</Notice>}
      {result && (
        <div className="card" data-testid="compare-result" data-identical={result.identical ? "true" : "false"}>
          <div className="row">
            <strong>{t("compare.similarity", { pct: (result.similarity * 100).toFixed(1) })}</strong>
            <span className="badge badge-ok" data-testid="compare-added">+{result.summary.added}</span>
            <span className="badge badge-error" data-testid="compare-removed">−{result.summary.removed}</span>
            <span className="badge badge-busy" data-testid="compare-changed">~{result.summary.changed}</span>
            <span className="grow" />
            <button className="btn small" type="button" onClick={() => void explain()} disabled={!!ai?.streaming} data-testid="compare-ai">✨ {t("compare.explain")}</button>
          </div>
          {result.identical && <p data-testid="compare-identical">{t("compare.identical")}</p>}
          <div className="diff">
            {result.changes.map((c, i) => (
              <div key={i} className={`diff-block ${c.kind}`} data-testid="diff-change" data-kind={c.kind}>
                <div className="muted small">{t(`compare.kind.${c.kind}` as UiKey)} ·{" "}
                  {c.page_a && <a href={routeHash("visor", result.a.document_id, { v: result.a.version, p: c.page_a })}>{t("compare.pageA", { p: c.page_a })}</a>}{" "}
                  {c.page_b && <a href={routeHash("visor", result.b.document_id, { v: result.b.version, p: c.page_b })}>{t("compare.pageB", { p: c.page_b })}</a>}</div>
                {c.text_a && <div className="diff-line removed">− {c.text_a}</div>}
                {c.text_b && <div className="diff-line added">+ {c.text_b}</div>}
              </div>
            ))}
            {result.truncated && <p className="muted small">{t("compare.truncated")}</p>}
          </div>
        </div>
      )}
      {ai && (
        <div className="card" data-testid="compare-ai-result">
          <h3>{t("compare.aiTitle")}</h3>
          {ai.streaming && !ai.text && <p className="muted"><span className="spinner" /> {t("chat.thinking")}</p>}
          <AnswerText text={ai.text} citations={ai.citations} />
          <CitationList citations={ai.citations} />
        </div>
      )}
      {!docs.length && <p className="muted">{t("docs.empty")} <a href={routeHash("cargar")} onClick={(e) => { e.preventDefault(); navigate(routeHash("cargar")); }}>{t("menu.upload")}</a></p>}
    </section>
  );
}

const REPORT_KINDS: { id: string; task: Task; label: "reports.kind.executive" | "reports.kind.summary" | "reports.kind.data"; prompt: "reports.prompt.executive" | "reports.prompt.summary" | "reports.prompt.data" }[] = [
  { id: "executive", task: "report", label: "reports.kind.executive", prompt: "reports.prompt.executive" },
  { id: "summary", task: "summary", label: "reports.kind.summary", prompt: "reports.prompt.summary" },
  { id: "data", task: "extract", label: "reports.kind.data", prompt: "reports.prompt.data" },
];

export function ReportsView({ conversations, onConversationsChanged, navigate }: {
  conversations: Conversation[]; onConversationsChanged: () => void; navigate: (h: string) => void;
}) {
  const { docs } = useDocuments();
  const [selected, setSelected] = useState<string[]>([]);
  const [kind, setKind] = useState("executive");
  const [focus, setFocus] = useState("");
  const [busy, setBusy] = useState(false);
  const [stage, setStage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [report, setReport] = useState<{ title: string; text: string; citations: Citation[]; conv: string } | null>(null);
  const previous = conversations.filter((c) => c.title.startsWith(`${t("reports.prefix")}:`));
  const generate = async () => {
    const k = REPORT_KINDS.find((x) => x.id === kind)!;
    setBusy(true); setError(null); setStage(t("chat.sending"));
    const titles = docs.filter((d) => selected.includes(d.id)).map((d) => d.title).join(", ");
    const title = conversationTitle(`${t(k.label)} — ${titles}`, `${t("reports.prefix")}: `);
    setReport({ title, text: "", citations: [], conv: "" });
    try {
      const conv = await api.createConversation(title);
      onConversationsChanged();
      let final: Message | null = null;
      const prompt = t(k.prompt) + (focus.trim() ? ` ${t("reports.focus")}: ${focus.trim()}` : "");
      await ask(conv.id, prompt, k.task, selected, preferredModel(), (ev) => {
        if (ev.type === "status") setStage(ev.stage);
        else if (ev.type === "token") { setStage(null); setReport((r) => r && { ...r, text: r.text + ev.text }); }
        else if (ev.type === "done") final = ev.message;
        else if (ev.type === "error") setError(ev.message);
      });
      const f = final as Message | null;
      setReport({ title, text: f?.content ?? "", citations: f?.citations ?? [], conv: conv.id });
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); setStage(null); }
  };
  const download = () => {
    if (!report) return;
    const blob = new Blob([reportMarkdown(report.title, report.text, report.citations, new Date())], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url; a.download = `${report.title.replace(/[^\p{L}\p{N} _-]+/gu, "").slice(0, 60).trim() || "informe"}.md`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  return (
    <section className="page" data-testid="view-informes">
      <header className="page-head"><h1>{t("menu.reports")}</h1></header>
      <div className="card stack">
        <label className="small">{t("reports.documents")}</label>
        <DocPicker docs={docs} selected={selected} onChange={setSelected} testId="report-docs" />
        <div className="row">
          <label className="small">{t("reports.kind")}
            <select value={kind} onChange={(e) => setKind(e.target.value)} data-testid="report-kind">
              {REPORT_KINDS.map((k) => <option key={k.id} value={k.id}>{t(k.label)}</option>)}
            </select></label>
          <input className="grow" placeholder={t("reports.focusPlaceholder")} value={focus} maxLength={300} onChange={(e) => setFocus(e.target.value)} />
          <button className="btn primary" type="button" disabled={!selected.length || busy} onClick={() => void generate()} data-testid="report-generate">{t("reports.generate")}</button>
        </div>
        <div className="muted small">{t("reports.help")}</div>
      </div>
      {error && <Notice kind="error" testId="report-error">{error}</Notice>}
      {report && (
        <div className="card" data-testid="report-result" data-done={busy ? "false" : "true"}>
          <div className="row"><h2 className="grow">{report.title}</h2>
            <button className="btn small" type="button" disabled={busy || !report.text} onClick={download} data-testid="report-download">{t("reports.download")}</button>
            {report.conv && <button className="btn small" type="button" onClick={() => navigate(routeHash("chat", report.conv))}>{t("reports.openChat")}</button>}</div>
          {stage && <p className="muted"><span className="spinner" /> {stage}</p>}
          <AnswerText text={report.text} citations={report.citations} />
          <CitationList citations={report.citations} />
        </div>
      )}
      {previous.length > 0 && (
        <div className="card"><h3>{t("reports.previous")}</h3>
          <ul className="list">{previous.map((c) => (
            <li key={c.id} className="list-row"><a className="grow" href={routeHash("chat", c.id)} onClick={(e) => { e.preventDefault(); navigate(routeHash("chat", c.id)); }}>{c.title}</a>
              <span className="muted small">{new Date(c.updated_at).toLocaleString("es-ES", { hour12: false })}</span></li>))}</ul></div>
      )}
    </section>
  );
}

export function SettingsView({ session, theme, onTheme, defaultModel, onDefaultModel, onLogout }: {
  session: Session; theme: ThemeId; onTheme: (t: ThemeId) => void; defaultModel: string | null; onDefaultModel: (m: string) => void; onLogout: () => void;
}) {
  const [models, setModels] = useState<Models | null>(null);
  const [cur, setCur] = useState("");
  const [next, setNext] = useState("");
  const [next2, setNext2] = useState("");
  const [msg, setMsg] = useState<{ kind: "ok" | "error"; text: string } | null>(null);
  useEffect(() => { api.models().then(setModels).catch(() => setModels(null)); }, []);
  const change = async (e: React.FormEvent) => {
    e.preventDefault();
    if (next !== next2) { setMsg({ kind: "error", text: t("settings.mismatch") }); return; }
    try { await api.password(cur, next); setMsg({ kind: "ok", text: t("settings.changed") }); setCur(""); setNext(""); setNext2(""); }
    catch (err) { setMsg({ kind: "error", text: (err as Error).message }); }
  };
  return (
    <section className="page" data-testid="view-configuracion">
      <header className="page-head"><h1>{t("menu.settings")}</h1></header>
      <div className="card stack">
        <h2>{t("settings.account")}</h2>
        <div>{t("settings.user")}: <strong data-testid="settings-username">{session.user.display_name || session.user.username}</strong> ({session.user.username})</div>
        <div className="muted small">{t("settings.role")}: {session.user.role === "ADMINISTRADOR" ? t("settings.roleAdmin") : t("settings.roleUser")}
          {session.expires_at ? ` · ${t("settings.expires", { date: new Date(session.expires_at).toLocaleString("es-ES", { hour12: false }) })}` : ""}</div>
        <button className="btn small" type="button" onClick={onLogout}>{t("session.logout")}</button>
      </div>
      <div className="card stack">
        <h2>{t("settings.appearance")}</h2>
        <div className="row">{THEMES.map((th) => (
          <label key={th.id} className="small"><input type="radio" name="theme" checked={theme === th.id} onChange={() => onTheme(th.id)} data-testid={`settings-theme-${th.id}`} /> {t(th.label)}</label>))}</div>
      </div>
      <div className="card stack">
        <h2>{t("settings.assistant")}</h2>
        <label className="small">{t("settings.defaultModel")}
          <select value={defaultModel ?? models?.default ?? ""} onChange={(e) => onDefaultModel(e.target.value)} data-testid="settings-model">
            {(models?.items ?? []).map((m) => <option key={m.name} value={m.name}>{modelLabel(m.label)}</option>)}
          </select></label>
        <div className="muted small">{t("settings.modelHelp")}</div>
      </div>
      <form className="card stack" onSubmit={change}>
        <h2>{t("settings.password")}</h2>
        <input type="password" autoComplete="current-password" placeholder={t("settings.current")} value={cur} onChange={(e) => setCur(e.target.value)} />
        <input type="password" autoComplete="new-password" placeholder={t("settings.new")} value={next} onChange={(e) => setNext(e.target.value)} />
        <input type="password" autoComplete="new-password" placeholder={t("settings.repeat")} value={next2} onChange={(e) => setNext2(e.target.value)} />
        <div className="muted small">{t("settings.policy")}</div>
        {msg && <Notice kind={msg.kind}>{msg.text}</Notice>}
        <button className="btn" type="submit" disabled={!cur || !next}>{t("settings.change")}</button>
      </form>
      <div className="card small muted">{t("settings.privacy")}</div>
    </section>
  );
}
