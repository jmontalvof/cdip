// Administration views (CR-0007, phase H). Every figure comes from a real source; when a source does not answer the
// view says so (never a guessed value).
import { useEffect, useState } from "react";
import { admin, ApiError } from "../api";
import { formatNumber, formatTime, moduleName, t, type UiKey } from "../i18n";
import { REFRESH_MAX, REFRESH_MIN, STATUS_META, THEMES, type ThemeId } from "../logic";
import type { AdminSettings, AdminUser, AuditEvent, DashboardEvent, IamUser, Overview, PlatformMetrics, SourceStats } from "../types";
import { AiConfigPanel } from "./AiConfig";
import { Logo } from "./Panels";
import { FileSettings } from "./FileSettings";

// ---------------------------------------------------------------- helpers
export function bytes(n: number | null | undefined): string {
  if (n === null || n === undefined || !Number.isFinite(n)) return "—";
  const u = ["B", "KB", "MB", "GB", "TB"];
  let v = n, i = 0;
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return `${formatNumber(v, i === 0 ? 0 : 1)} ${u[i]}`;
}

export function duration(s: number | null | undefined): string {
  if (s === null || s === undefined) return "—";
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
  return d ? `${d} d ${h} h` : h ? `${h} h ${m} min` : `${m} min ${Math.floor(s % 60)} s`;
}

function Stat({ label, value, hint, testId }: { label: string; value: string | number; hint?: string; testId?: string }) {
  return (
    <div className="stat" data-testid={testId}>
      <div className="stat-label">{label}</div>
      <div className="stat-value">{typeof value === "number" ? formatNumber(value, 1) : value}</div>
      {hint && <div className="stat-hint">{hint}</div>}
    </div>
  );
}

function Bar({ percent, testId }: { percent: number | null | undefined; testId?: string }) {
  const p = percent === null || percent === undefined ? 0 : Math.max(0, Math.min(100, percent));
  const tone = p >= 90 ? "var(--st-red)" : p >= 75 ? "var(--st-yellow)" : "var(--st-green)";
  return <div className="bar" data-testid={testId} data-value={p}><div style={{ width: `${p}%`, background: tone }} /></div>;
}

/** Card for one source: shows its data or says clearly that it is not available. */
function Source({ title, src, children, testId }: { title: string; src: SourceStats | undefined; children: (d: Record<string, any>) => React.ReactNode; testId: string }) {
  return (
    <section className="card" data-testid={testId} data-status={src?.status ?? "pending"}>
      <div className="card-head"><h2>{title}</h2>
        {src?.status === "ok" && <span className="muted small">{t("admin.latency", { ms: src.latency_ms ?? "—" })}</span>}</div>
      {!src && <p className="muted">{t("app.loading")}</p>}
      {src && src.status !== "ok" && <p className="banner error" data-testid="source-unavailable">
        {src.status === "not_configured" ? t("admin.notConfigured") : t("admin.sourceDown", { error: src.error ?? "—" })}</p>}
      {src?.status === "ok" && src.data && children(src.data)}
    </section>
  );
}

// ---------------------------------------------------------------- login
export function AdminLogin({ onLogin }: { onLogin: (u: AdminUser) => void }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!username || !password) { setError(t("login.missing")); return; }
    setBusy(true); setError(null);
    try { onLogin((await admin.login(username.trim(), password)).user); }
    catch (err) { setError(err instanceof ApiError ? err.message : t("app.network")); }
    finally { setBusy(false); setPassword(""); }
  };
  return (
    <div className="login-wrap" data-testid="login">
      <form className="login-card card" onSubmit={submit} noValidate>
        <div className="login-brand"><Logo /><div><strong>CDIP</strong><div className="muted">{t("login.subtitle")}</div></div></div>
        <h1>{t("login.title")}</h1>
        <p className="muted small">{t("login.help")}</p>
        <label>{t("login.username")}<input data-testid="login-username" autoComplete="username" value={username} maxLength={64} onChange={(e) => setUsername(e.target.value)} /></label>
        <label>{t("login.password")}<input data-testid="login-password" type="password" autoComplete="current-password" value={password} maxLength={256} onChange={(e) => setPassword(e.target.value)} /></label>
        {error && <div className="banner error" data-testid="login-error" role="alert">{error}</div>}
        <button className="btn primary" type="submit" disabled={busy} data-testid="login-submit">{busy ? t("login.busy") : t("login.submit")}</button>
      </form>
    </div>
  );
}

// ---------------------------------------------------------------- menu
export const ADMIN_MENU: { route: string; label: UiKey; icon: string }[] = [
  { route: "", label: "menu.dashboard", icon: "◎" },
  { route: "servicios", label: "menu.services", icon: "⛁" },
  { route: "almacenamiento", label: "menu.storage", icon: "🗄" },
  { route: "procesamiento", label: "menu.processing", icon: "⚙" },
  { route: "ia", label: "menu.ai", icon: "✦" },
  { route: "usuarios", label: "menu.users", icon: "👥" },
  { route: "monitorizacion", label: "menu.monitoring", icon: "📈" },
  { route: "auditoria", label: "menu.audit", icon: "📜" },
  { route: "configuracion", label: "menu.settings", icon: "🔧" },
];

export function AdminMenu({ current, open, onNavigate, overview }: { current: string; open: boolean; onNavigate: (h: string) => void; overview: Overview | null }) {
  const problems = overview?.modules.filter((m) => m.visual_status === "ERROR" || m.visual_status === "DEGRADED").length ?? 0;
  return (
    <nav className={`sidebar ${open ? "open" : "collapsed"}`} data-testid="sidebar" data-open={open ? "true" : "false"} aria-label={t("nav.aria")}>
      {ADMIN_MENU.map((m) => (
        <a key={m.route} href={`#/${m.route}`} data-testid={`menu-${m.route || "dashboard"}`}
           className={`nav-item ${current === m.route ? "active" : ""}`}
           onClick={(e) => { e.preventDefault(); onNavigate(`#/${m.route}`); }}>
          <span className="nav-icon">{m.icon}</span><span className="nav-label">{t(m.label)}</span>
          {m.route === "servicios" && problems > 0 && <span className="badge st-error" data-testid="services-problems">{problems}</span>}
        </a>
      ))}
    </nav>
  );
}

// ---------------------------------------------------------------- views
export function ServicesView({ overview, metrics, onNavigate }: { overview: Overview | null; metrics: PlatformMetrics | null; onNavigate: (h: string) => void }) {
  if (!overview) return <p className="muted">{t("app.loading")}</p>;
  return (
    <section className="card" data-testid="view-servicios">
      <div className="card-head"><h2>{t("menu.services")}</h2><span className="muted small">{t("services.help")}</span></div>
      <div className="table-wrap"><table className="table" data-testid="services-table">
        <thead><tr><th>{t("table.module")}</th><th>{t("table.status")}</th><th>{t("table.lifecycle")}</th><th>{t("table.health")}</th>
          <th>{t("services.readiness")}</th><th>{t("services.memory")}</th><th>{t("services.uptime")}</th><th>{t("services.requests")}</th></tr></thead>
        <tbody>{overview.modules.map((m) => {
          const p = metrics?.processes[m.id];
          return (
            <tr key={m.id} data-testid="service-row" data-module={m.id} data-status={m.visual_status}>
              <td><a href={`#/module/${m.id}`} data-testid={`nav-${m.id}`} onClick={(e) => { e.preventDefault(); onNavigate(`#/module/${m.id}`); }}>
                <strong>{m.id}</strong> · {moduleName(m.id, m.name)}</a></td>
              <td><span className={`badge st-${m.visual_status.toLowerCase()}`}>{STATUS_META[m.visual_status].label}</span></td>
              <td>{m.state ?? "—"}</td><td>{m.health ?? "—"}</td>
              <td>{p?.status === "ok" ? `${p.readiness_ms} ms` : t("admin.na")}</td>
              <td>{p?.rss_bytes ? bytes(p.rss_bytes) : t("admin.notPublished")}</td>
              <td>{p?.uptime_s !== undefined && p?.uptime_s !== null ? duration(p.uptime_s) : "—"}</td>
              <td>{p?.http_requests_total ?? "—"}</td>
            </tr>);
        })}</tbody>
      </table></div>
    </section>
  );
}

export function StorageView({ metrics }: { metrics: PlatformMetrics | null }) {
  const host = metrics?.host;
  return (
    <div className="admin-grid" data-testid="view-almacenamiento">
      <Source title={t("storage.repository")} src={metrics?.stats.M03} testId="storage-repository">{(d) => (
        <>
          <div className="stats">
            <Stat label={t("storage.stored")} value={d.documents?.stored ?? 0} testId="storage-documents" />
            <Stat label={t("storage.archived")} value={d.documents?.archived ?? 0} />
            <Stat label={t("storage.deleted")} value={d.documents?.deleted ?? 0} />
            <Stat label={t("storage.versions")} value={d.versions ?? 0} />
            <Stat label={t("storage.blobs")} value={d.blobs ?? 0} />
            <Stat label={t("storage.used")} value={bytes(d.stored_bytes)} hint={t("storage.quota", { q: bytes(d.quota_bytes) })} testId="storage-used" />
          </div>
          <Bar percent={d.quota_bytes ? (100 * d.stored_bytes) / d.quota_bytes : null} testId="storage-quota-bar" />
          <div className="stats">
            <Stat label={t("storage.integrityOk")} value={d.integrity?.ok ?? 0} />
            <Stat label={t("storage.corrupted")} value={d.integrity?.corrupted ?? 0} />
            <Stat label={t("storage.missing")} value={d.integrity?.missing ?? 0} />
            <Stat label={t("storage.maxSize")} value={d.max_document_bytes ? bytes(d.max_document_bytes) : t("files.noLimit")} />
            <Stat label={t("storage.retention")} value={t("storage.days", { d: d.retention_days ?? "—" })} />
          </div>
        </>)}</Source>
      <FileSettings />
      <section className="card" data-testid="storage-host">
        <div className="card-head"><h2>{t("storage.hostDisk")}</h2></div>
        {host?.disk ? (<>
          <div className="stats"><Stat label={t("storage.diskUsed")} value={`${host.disk.used_percent} %`} testId="host-disk" />
            <Stat label={t("storage.diskFree")} value={bytes(host.disk.free_bytes)} /><Stat label={t("storage.diskTotal")} value={bytes(host.disk.total_bytes)} /></div>
          <Bar percent={host.disk.used_percent} />
        </>) : <p className="muted">{t("admin.na")}</p>}
      </section>
    </div>
  );
}

function jobs(d: Record<string, any> | undefined, keys: string[]) {
  return keys.map((k) => <Stat key={k} label={t(`jobs.${k}` as UiKey)} value={d?.[k] ?? 0} testId={`jobs-${k}`} />);
}

export function ProcessingView({ metrics }: { metrics: PlatformMetrics | null }) {
  return (
    <div className="admin-grid" data-testid="view-procesamiento">
      <Source title={t("processing.extraction")} src={metrics?.stats.M04} testId="processing-extraction">{(d) => (
        <>
          <div className="stats">{jobs(d.jobs, ["queued", "processing", "done", "error"])}</div>
          <div className="stats">
            <Stat label={t("processing.documents")} value={d.documents_processed ?? 0} />
            <Stat label={t("processing.pages")} value={d.pages ?? 0} testId="processing-pages" />
            <Stat label={t("processing.ocr")} value={d.ocr_pages ?? 0} />
            <Stat label={t("processing.tables")} value={d.tables ?? 0} />
            <Stat label={t("processing.images")} value={d.images ?? 0} />
            <Stat label={t("processing.chunks")} value={d.chunks ?? 0} />
            <Stat label={t("processing.avg")} value={`${formatNumber(d.avg_processing_s ?? 0, 2)} s`} />
          </div>
        </>)}</Source>
      <Source title={t("processing.index")} src={metrics?.stats.M05} testId="processing-index">{(d) => (
        <div className="stats">{jobs(d.jobs, ["queued", "indexing", "done", "error"])}
          <Stat label={t("processing.indexed")} value={d.documents_indexed ?? 0} /></div>)}</Source>
    </div>
  );
}

export function AiView({ metrics }: { metrics: PlatformMetrics | null }) {
  return (
    <div className="stack" data-testid="view-ia">
    <AiConfigPanel />
    <div className="admin-grid">
      <Source title={t("ai.rag")} src={metrics?.stats.M07} testId="ai-rag">{(d) => (
        <>
          <ul className="models" data-testid="ai-models">{(d.models ?? []).map((m: { name: string; available: boolean }) => (
            <li key={m.name}><span className={`badge ${m.available ? "st-healthy" : "st-error"}`}>{m.available ? t("ai.loaded") : t("ai.missing")}</span>
              {" "}<code>{m.name}</code>{m.name === d.default_model ? ` · ${t("ai.default")}` : ""}</li>))}</ul>
          <div className="stats">
            <Stat label={t("ai.queries")} value={d.queries_24h ?? 0} testId="ai-queries" />
            <Stat label={t("ai.latency")} value={`${formatNumber((d.avg_latency_ms_24h ?? 0) / 1000, 1)} s`} />
            <Stat label={t("ai.firstToken")} value={`${formatNumber((d.avg_first_token_ms_24h ?? 0) / 1000, 1)} s`} />
            <Stat label={t("ai.noEvidence")} value={d.no_evidence_24h ?? 0} />
            <Stat label={t("ai.errors")} value={d.errors_24h ?? 0} />
            <Stat label={t("ai.conversations")} value={d.conversations ?? 0} />
          </div>
          <h3>{t("ai.byTask")}</h3>
          <div className="stats">{Object.entries(d.queries_by_task_24h ?? {}).map(([k, v]) => <Stat key={k} label={t(`task.${k}` as UiKey)} value={v as number} />)}</div>
          <h3>{t("ai.guardrails")}</h3>
          {(d.guardrail_events_24h ?? []).length === 0 ? <p className="muted small">{t("ai.noGuardrails")}</p> : (
            <table className="table small"><tbody>{d.guardrail_events_24h.map((g: { stage: string; kind: string; action: string; count: number }, i: number) => (
              <tr key={i}><td>{g.stage}</td><td>{g.kind}</td><td>{g.action}</td><td>{g.count}</td></tr>))}</tbody></table>)}
        </>)}</Source>
      <Source title={t("ai.vectors")} src={metrics?.stats.M05} testId="ai-vectors">{(d) => (
        <div className="stats">
          <Stat label={t("ai.embedModel")} value={`${d.model} (${d.dimension})`} />
          <Stat label={t("ai.chunks")} value={d.chunks ?? 0} />
          <Stat label={t("ai.cache")} value={d.embeddings_cached ?? 0} hint={t("ai.reused", { n: d.embeddings_reused ?? 0 })} />
          <Stat label={t("ai.searches")} value={d.searches_24h ?? 0} />
          <Stat label={t("ai.searchLatency")} value={`${formatNumber(d.avg_search_ms_24h ?? 0, 0)} ms`} />
        </div>)}</Source>
    </div>
    </div>
  );
}

export function UsersView() {
  const [users, setUsers] = useState<IamUser[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [form, setForm] = useState({ username: "", display_name: "", role: "USUARIO", password: "" });
  const load = () => admin.users().then((r) => { setUsers(r.items); setError(null); }).catch((e) => setError((e as Error).message));
  useEffect(() => { void load(); }, []);
  const act = async (fn: () => Promise<unknown>, ok: string) => {
    try { await fn(); setMsg(ok); setError(null); await load(); } catch (e) { setError((e as Error).message); setMsg(null); }
  };
  return (
    <div className="admin-grid" data-testid="view-usuarios">
      <section className="card">
        <div className="card-head"><h2>{t("menu.users")}</h2></div>
        {error && <div className="banner error" role="alert" data-testid="users-error">{error}</div>}
        {msg && <div className="banner" data-testid="users-msg">{msg}</div>}
        <div className="table-wrap"><table className="table" data-testid="users-table">
          <thead><tr><th>{t("users.username")}</th><th>{t("users.name")}</th><th>{t("users.role")}</th><th>{t("users.state")}</th>
            <th>{t("users.lastLogin")}</th><th>{t("users.actions")}</th></tr></thead>
          <tbody>{(users ?? []).map((u) => (
            <tr key={u.id} data-testid="user-row" data-username={u.username}>
              <td><strong>{u.username}</strong></td><td>{u.display_name}</td>
              <td><select value={u.role} data-testid="user-role" onChange={(e) => void act(() => admin.updateUser(u.id, { role: e.target.value }), t("users.updated"))}>
                <option value="USUARIO">{t("users.roleUser")}</option><option value="ADMINISTRADOR">{t("users.roleAdmin")}</option></select></td>
              <td data-testid="user-state">{!u.active ? t("users.inactive") : u.locked ? t("users.locked") : t("users.active")}</td>
              <td>{u.last_login_at ? formatTime(u.last_login_at) : "—"}</td>
              <td className="actions">
                <button className="btn small" type="button" data-testid="user-toggle"
                        onClick={() => void act(() => admin.updateUser(u.id, { active: !u.active }), t("users.updated"))}>{u.active ? t("users.deactivate") : t("users.activate")}</button>
                {u.locked && <button className="btn small" type="button" data-testid="user-unlock" onClick={() => void act(() => admin.updateUser(u.id, { unlock: true }), t("users.updated"))}>{t("users.unlock")}</button>}
                <button className="btn small" type="button" data-testid="user-reset" onClick={() => {
                  const pw = window.prompt(t("users.newPassword"));
                  if (pw) void act(() => admin.updateUser(u.id, { password: pw }), t("users.passwordReset"));
                }}>{t("users.reset")}</button>
              </td>
            </tr>))}</tbody>
        </table></div>
      </section>
      <form className="card stack" data-testid="user-create" onSubmit={(e) => { e.preventDefault(); void act(() => admin.createUser(form), t("users.created")).then(() => setForm({ username: "", display_name: "", role: "USUARIO", password: "" })); }}>
        <h2>{t("users.new")}</h2>
        <input placeholder={t("users.username")} value={form.username} maxLength={64} onChange={(e) => setForm({ ...form, username: e.target.value })} data-testid="new-username" />
        <input placeholder={t("users.name")} value={form.display_name} maxLength={80} onChange={(e) => setForm({ ...form, display_name: e.target.value })} data-testid="new-name" />
        <select value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })} data-testid="new-role">
          <option value="USUARIO">{t("users.roleUser")}</option><option value="ADMINISTRADOR">{t("users.roleAdmin")}</option></select>
        <input type="password" autoComplete="new-password" placeholder={t("users.initialPassword")} value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} data-testid="new-password" />
        <div className="muted small">{t("users.policy")}</div>
        <button className="btn primary" type="submit" disabled={!form.username || !form.password} data-testid="new-submit">{t("users.create")}</button>
      </form>
    </div>
  );
}

export function MonitoringView({ metrics, overview }: { metrics: PlatformMetrics | null; overview: Overview | null }) {
  const h = metrics?.host;
  return (
    <div className="admin-grid" data-testid="view-monitorizacion" data-generated={metrics?.generated_at ?? ""}>
      <section className="card" data-testid="monitoring-host">
        <div className="card-head"><h2>{t("monitoring.host")}</h2><span className="muted small">{t("monitoring.source")}</span></div>
        {!h ? <p className="muted">{t("app.loading")}</p> : (<>
          <div className="stats">
            <Stat label={t("monitoring.cpu")} value={h.cpu_percent === null ? t("monitoring.measuring") : `${h.cpu_percent} %`} hint={t("monitoring.cpus", { n: h.cpus ?? "—" })} testId="host-cpu" />
            <Stat label={t("monitoring.load")} value={h.load ? `${h.load["1m"]} · ${h.load["5m"]} · ${h.load["15m"]}` : "—"} testId="host-load" />
            <Stat label={t("monitoring.memory")} value={h.memory ? `${h.memory.used_percent} %` : "—"} hint={h.memory ? `${bytes(h.memory.total_bytes - h.memory.available_bytes)} / ${bytes(h.memory.total_bytes)}` : ""} testId="host-memory" />
            <Stat label={t("monitoring.disk")} value={h.disk ? `${h.disk.used_percent} %` : "—"} />
            <Stat label={t("monitoring.uptime")} value={duration(h.uptime_s)} />
          </div>
          <Bar percent={h.memory?.used_percent} />
        </>)}
      </section>
      <section className="card" data-testid="monitoring-processes">
        <div className="card-head"><h2>{t("monitoring.services")}</h2><span className="muted small">{metrics ? t("monitoring.updated", { time: formatTime(metrics.generated_at) }) : ""}</span></div>
        <div className="table-wrap"><table className="table">
          <thead><tr><th>{t("table.module")}</th><th>{t("services.readiness")}</th><th>{t("services.memory")}</th><th>{t("services.uptime")}</th><th>{t("services.requests")}</th></tr></thead>
          <tbody>{Object.entries(metrics?.processes ?? {}).map(([id, p]) => (
            <tr key={id} data-testid="process-row" data-module={id} data-status={p.status}>
              <td><strong>{id}</strong> · {moduleName(id, overview?.modules.find((m) => m.id === id)?.name ?? id)}</td>
              <td>{p.status === "ok" ? `${p.readiness ?? "—"} · ${p.readiness_ms} ms` : t("admin.sourceDown", { error: p.error ?? "—" })}</td>
              <td>{p.rss_bytes ? bytes(p.rss_bytes) : t("admin.notPublished")}</td>
              <td>{p.uptime_s !== undefined && p.uptime_s !== null ? duration(p.uptime_s) : "—"}</td>
              <td>{p.http_requests_total ?? "—"}</td>
            </tr>))}</tbody>
        </table></div>
        {metrics?.self && <p className="muted small">{t("monitoring.self", { mem: bytes(metrics.self.memory_bytes), cpu: metrics.self.cpu_percent ?? "—" })}</p>}
      </section>
    </div>
  );
}

export function AuditView({ events }: { events: DashboardEvent[] }) {
  const [items, setItems] = useState<AuditEvent[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState("");
  useEffect(() => { admin.audit(300).then((r) => setItems(r.items)).catch((e) => setError((e as Error).message)); }, []);
  const f = filter.toLowerCase();
  const shown = (items ?? []).filter((a) => !f || `${a.action} ${a.target} ${a.outcome} ${a.actor}`.toLowerCase().includes(f));
  return (
    <div className="admin-grid" data-testid="view-auditoria">
      <section className="card">
        <div className="card-head"><h2>{t("audit.title")}</h2>
          <input className="search" placeholder={t("audit.filter")} value={filter} onChange={(e) => setFilter(e.target.value)} data-testid="audit-filter" /></div>
        <p className="muted small">{t("audit.help")}</p>
        {error && <div className="banner error">{error}</div>}
        <div className="table-wrap"><table className="table" data-testid="audit-table">
          <thead><tr><th>{t("audit.when")}</th><th>{t("audit.action")}</th><th>{t("audit.target")}</th><th>{t("audit.outcome")}</th><th>{t("audit.source")}</th></tr></thead>
          <tbody>{shown.map((a) => (
            <tr key={a.seq} data-testid="audit-row" data-action={a.action} data-outcome={a.outcome}>
              <td>{formatTime(a.ts)}</td><td><code>{a.action}</code></td><td>{a.target || "—"}</td>
              <td><span className={`badge ${a.outcome === "ok" ? "st-healthy" : "st-error"}`}>{a.outcome}</span></td><td>{a.source_module}</td></tr>))}</tbody>
        </table></div>
      </section>
      <section className="card" data-testid="panel-events">
        <div className="card-head"><h2>{t("audit.events")}</h2></div>
        <ul className="event-list">{events.slice(0, 100).map((e) => (
          <li key={e.event_id} className={`ev ev-${e.severity}`} data-testid="admin-event"><span className="muted small">{formatTime(e.at)}</span> <strong>{e.module_id ?? "—"}</strong> {e.message}</li>))}</ul>
      </section>
    </div>
  );
}

export function SettingsView({ user, theme, onTheme, refresh, onRefresh }: {
  user: AdminUser; theme: ThemeId; onTheme: (t: ThemeId) => void; refresh: number; onRefresh: (s: number) => void;
}) {
  const [s, setS] = useState<AdminSettings | null>(null);
  const [cur, setCur] = useState(""); const [nw, setNw] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  useEffect(() => { admin.settings().then(setS).catch(() => setS(null)); }, []);
  return (
    <div className="admin-grid" data-testid="view-configuracion">
      <section className="card stack">
        <h2>{t("settings.panel")}</h2>
        <label>{t("topbar.refresh")}
          <select value={refresh} onChange={(e) => onRefresh(Number(e.target.value))} data-testid="settings-refresh">
            {Array.from({ length: REFRESH_MAX - REFRESH_MIN + 1 }, (_, i) => i + REFRESH_MIN).map((x) => <option key={x} value={x}>{t("topbar.refreshSeconds", { s: x })}</option>)}
          </select></label>
        <div className="row">{THEMES.map((th) => (
          <label key={th.id} className="small"><input type="radio" name="theme" checked={theme === th.id} onChange={() => onTheme(th.id)} /> {th.label}</label>))}</div>
        {s && (<dl className="kv small" data-testid="settings-info">
          <dt>{t("settings.version")}</dt><dd>{s.version} ({s.environment})</dd>
          <dt>{t("settings.metricsPoll")}</dt><dd>{s.metrics_poll_interval_s} s</dd>
          <dt>{t("settings.corePoll")}</dt><dd>{s.core_poll_interval_s} s</dd>
          <dt>{t("settings.sources")}</dt><dd>{Object.entries(s.sources).map(([k, v]) => `${k}: ${v ? "✓" : "✗"}`).join(" · ")}</dd>
          <dt>{t("settings.portal")}</dt><dd>{s.assistant_portal_url ? <a href={s.assistant_portal_url} target="_blank" rel="noreferrer">{s.assistant_portal_url}</a> : "—"}</dd>
        </dl>)}
      </section>
      <form className="card stack" onSubmit={async (e) => {
        e.preventDefault();
        try { await admin.password(cur, nw); setMsg({ ok: true, text: t("settings.passwordChanged") }); setCur(""); setNw(""); }
        catch (err) { setMsg({ ok: false, text: (err as Error).message }); }
      }}>
        <h2>{t("settings.password", { user: user.username })}</h2>
        <input type="password" autoComplete="current-password" placeholder={t("settings.current")} value={cur} onChange={(e) => setCur(e.target.value)} />
        <input type="password" autoComplete="new-password" placeholder={t("settings.new")} value={nw} onChange={(e) => setNw(e.target.value)} />
        {msg && <div className={`banner ${msg.ok ? "" : "error"}`}>{msg.text}</div>}
        <button className="btn" type="submit" disabled={!cur || !nw}>{t("settings.change")}</button>
      </form>
    </div>
  );
}
