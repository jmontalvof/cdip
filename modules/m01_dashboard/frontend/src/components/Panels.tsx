import type { DashboardEvent, Indicator, ModuleView, Overview } from "../types";
import { REFRESH_MAX, REFRESH_MIN, STATUS_META, THEMES, type ThemeId } from "../logic";
import { formatNumber, formatTime, indicatorValue, label, moduleName, t } from "../i18n";

// ---------------------------------------------------------------- brand / top bar
export function Logo() {
  return (
    <svg className="logo" viewBox="0 0 40 40" aria-hidden="true">
      <rect width="40" height="40" rx="10" className="logo-bg" />
      <circle cx="20" cy="20" r="6.5" className="logo-core" />
      <circle cx="20" cy="20" r="13" className="logo-ring" />
      {[0, 60, 120, 180, 240, 300].map((a) => (
        <circle key={a} cx={20 + 13 * Math.cos((a * Math.PI) / 180)} cy={20 + 13 * Math.sin((a * Math.PI) / 180)} r="2.2" className="logo-sat" />
      ))}
    </svg>
  );
}

interface TopBarProps {
  overview: Overview | null;
  theme: ThemeId;
  onTheme: (t: ThemeId) => void;
  refresh: number;
  onRefresh: (s: number) => void;
  paused: boolean;
  onPause: () => void;
  lastUpdate: string | null;
  error: string | null;
  onToggleSidebar: () => void;
  onAssistant: () => void;
  user?: { username: string; display_name: string | null } | null;
  onLogout?: () => void;
}

export function TopBar(p: TopBarProps) {
  const core = p.overview?.core;
  const link = p.error ? "error" : core?.reachable ? "ok" : core ? "error" : "pending";
  const assistant = p.overview?.modules.find((m) => m.id === "M02");
  return (
    <header className="topbar">
      <button type="button" className="icon-btn" data-testid="toggle-sidebar" aria-label={t("topbar.toggleSidebar")} onClick={p.onToggleSidebar}>☰</button>
      <div className="brand">
        <Logo />
        <div>
          <div className="brand-acronym" data-testid="brand-acronym">CDIP</div>
          <div className="brand-name" data-testid="brand-name">Cognitive Document Intelligence Platform</div>
        </div>
      </div>
      <div className="topbar-spacer" />
      <div className={`link-chip link-${link}`} data-testid="core-link" title={core?.error ?? p.error ?? ""}>
        <span className="dot" />
        {link === "ok" ? t("topbar.coreConnected", { ms: core?.latency_ms !== null && core?.latency_ms !== undefined ? formatNumber(core.latency_ms) : "—" })
          : link === "pending" ? t("topbar.connecting") : t("topbar.coreUnavailable")}
      </div>
      <label className="refresh-control">
        <span>{t("topbar.refresh")}</span>
        <select data-testid="refresh-select" value={p.refresh} onChange={(e) => p.onRefresh(Number(e.target.value))}>
          {Array.from({ length: REFRESH_MAX - REFRESH_MIN + 1 }, (_, i) => i + REFRESH_MIN).map((s) => (
            <option key={s} value={s}>{t("topbar.refreshSeconds", { s })}</option>
          ))}
        </select>
        <button type="button" className="icon-btn" data-testid="pause" aria-pressed={p.paused} onClick={p.onPause}
                title={p.paused ? t("topbar.resume") : t("topbar.pause")} aria-label={p.paused ? t("topbar.resume") : t("topbar.pause")}>{p.paused ? "▶" : "⏸"}</button>
      </label>
      <div className="last-update" data-testid="last-update">{t("topbar.updated", { time: formatTime(p.lastUpdate) })}</div>
      <div className="theme-switch" role="radiogroup" aria-label={t("theme.group")}>
        {THEMES.map((th) => (
          <button key={th.id} type="button" role="radio" aria-checked={p.theme === th.id} data-testid={`theme-${th.id}`}
                  className={p.theme === th.id ? "active" : ""} onClick={() => p.onTheme(th.id)}>{th.label}</button>
        ))}
      </div>
      <button type="button" className="assistant-btn" data-testid="assistant-open" onClick={p.onAssistant}>
        <span>{t("topbar.assistant")}</span>
        {assistant && (
          <span className={`badge st-${assistant.visual_status.toLowerCase()}`} data-status={assistant.visual_status}
                title={assistant.visual_status}>{STATUS_META[assistant.visual_status].label}</span>
        )}
      </button>
      {p.user && (
        <div className="user-box" data-testid="user-box">
          <span data-testid="user-name">{p.user.display_name || p.user.username}</span>
          <button type="button" className="btn small" data-testid="logout" onClick={p.onLogout}>{t("session.logout")}</button>
        </div>
      )}
    </header>
  );
}

// ---------------------------------------------------------------- sidebar
export function Sidebar({ modules, open, current, onNavigate }: {
  modules: ModuleView[]; open: boolean; current: string; onNavigate: (hash: string) => void;
}) {
  return (
    <nav className={`sidebar ${open ? "open" : "collapsed"}`} data-testid="sidebar" data-open={open ? "true" : "false"} aria-label={t("nav.aria")}>
      <a href="#/" className={`nav-item ${current === "dashboard" ? "active" : ""}`} data-testid="nav-dashboard"
         onClick={(e) => { e.preventDefault(); onNavigate("#/"); }}>
        <span className="nav-icon">◎</span><span className="nav-label">{t("nav.dashboard")}</span>
      </a>
      <div className="nav-section">{t("nav.catalog")}</div>
      {modules.map((m) => (
        <a key={m.id} href={`#/module/${m.id}`} data-testid={`nav-${m.id}`}
           title={`${m.id} · ${moduleName(m.id, m.name)} — ${STATUS_META[m.visual_status].label}`}
           className={`nav-item ${current === m.id ? "active" : ""}`}
           onClick={(e) => { e.preventDefault(); onNavigate(`#/module/${m.id}`); }}>
          <span className="dot" style={{ background: `var(${STATUS_META[m.visual_status].cssVar})` }} />
          <span className="nav-id">{m.id}</span><span className="nav-label">{moduleName(m.id, m.name)}</span>
        </a>
      ))}
    </nav>
  );
}

// ---------------------------------------------------------------- indicators
export function IndicatorCards({ indicators }: { indicators: Indicator[] }) {
  return (
    <section className="indicators" data-testid="indicators" aria-label={t("indicators.aria")}>
      {indicators.map((i) => (
        <article key={i.key} className={`indicator cat-${i.category} ind-${i.status.toLowerCase()}`} data-testid={`indicator-${i.key}`}
                 data-status={i.status} title={t("indicators.source", { source: i.source })}>
          <div className="indicator-top">
            <span className="indicator-cat">{label("indicator_category", i.category)}</span>
            <span className="indicator-provider" title={moduleName(i.provider_module)}>{i.provider_module}</span>
          </div>
          <div className="indicator-label">{i.label}</div>
          {i.status === "AVAILABLE" && i.value !== null ? (
            <div className={`indicator-value ${typeof i.value === "string" ? "text" : ""}`} data-testid={`indicator-value-${i.key}`} data-value={String(i.value)} title={String(i.value)}>
              {indicatorValue(i.value)}{i.unit ? <small> {i.unit}</small> : null}
            </div>
          ) : (
            <div className="indicator-value none">
              <span className={`badge ${i.status === "NOT_IMPLEMENTED" ? "st-not_implemented" : "st-degraded"}`} title={i.status}>
                {label("indicator_status", i.status)}
              </span>
            </div>
          )}
          <div className="indicator-detail">{i.detail ?? ""}</div>
        </article>
      ))}
    </section>
  );
}

// ---------------------------------------------------------------- right status panel
export function StatusPanel({ overview }: { overview: Overview }) {
  const s = overview.safety;
  const self = overview.resources.self;
  return (
    <aside className="status-panel card" data-testid="status-panel">
      <h2>{t("status.title")}</h2>
      <div className="kv">
        <span>{t("status.platform")}</span>
        <b data-testid="services-overall" data-value={overview.services?.overall ?? ""} title={overview.services?.overall ?? ""}>
          {overview.services ? label("health", overview.services.overall) : t("status.noData")}
        </b>
        <span>{t("status.core")}</span>
        <b>{overview.core.reachable
          ? `${label("health", overview.core.status)} · ${overview.core.latency_ms !== null ? formatNumber(overview.core.latency_ms) : "—"} ms`
          : t("status.coreUnreachable")}</b>
        <span>{t("status.registration")}</span>
        <b data-testid="registration-status" data-value={overview.registration.status} title={overview.registration.status}>
          {label("registration", overview.registration.status)}
        </b>
      </div>
      <h3>{t("status.security")}</h3>
      {s ? (
        <div className="kv">
          <span>{t("status.mode")}</span>
          <b className={s.mode === "fail_closed" ? "warn" : ""} data-testid="safety-mode" data-value={s.mode} title={s.mode.toUpperCase()}>
            {label("safety_mode", s.mode)}
          </b>
          <span>{t("status.agentExecution")}</span><b>{s.agent_execution_allowed ? t("status.allowed") : t("status.denied")}</b>
          <span>{t("status.defaultDecision")}</span><b title={s.default_policy_decision}>{label("policy_decision", s.default_policy_decision)}</b>
          <span>{t("status.retrievedContent")}</span><b title={s.retrieved_content_trust}>{label("trust", s.retrieved_content_trust)}</b>
          <span>{t("status.uploads")}</span><b>{t("status.disabled")}</b>
        </div>
      ) : <p className="muted">{t("status.noCoreData")}</p>}
      <h3>{t("status.resources")}</h3>
      {self ? (
        <div className="kv" data-testid="resources-self">
          <span>{t("status.memory")}</span>
          <b>{formatNumber(self.memory_bytes / 1048576)} MiB{self.memory_limit_bytes ? ` / ${formatNumber(self.memory_limit_bytes / 1048576, 0)} MiB` : ""}</b>
          <span>{t("status.cpu")}</span><b>{self.cpu_percent === null ? t("status.measuring") : `${formatNumber(self.cpu_percent, 2)} %`}</b>
          <span>{t("status.processes")}</span><b>{self.pids ?? "—"}</b>
        </div>
      ) : <p className="muted">{t("status.cgroupDisabled")}</p>}
      <p className="muted small">
        {t("status.platformResources", { status: label("indicator_status", overview.resources.platform.status),
          detail: overview.resources.platform.detail ?? (overview.resources.platform.host?.memory
            ? t("status.hostSummary", { mem: overview.resources.platform.host.memory.used_percent, disk: overview.resources.platform.host.disk?.used_percent ?? "—" })
            : "") })}
      </p>
      <h3>{t("status.modules")}</h3>
      <ul className="module-list">
        {overview.modules.map((m) => (
          <li key={m.id} data-testid={`status-${m.id}`} data-status={m.visual_status}>
            <span className="dot" style={{ background: `var(${STATUS_META[m.visual_status].cssVar})` }} />
            <span className="nav-id">{m.id}</span><span className="grow">{moduleName(m.id, m.name)}</span>
            <span className={`badge st-${m.visual_status.toLowerCase()}`} title={m.visual_status}>{STATUS_META[m.visual_status].label}</span>
          </li>
        ))}
      </ul>
    </aside>
  );
}

// ---------------------------------------------------------------- bottom events panel
export function EventsPanel({ events, modules, open, onToggle }: {
  events: DashboardEvent[]; modules: ModuleView[]; open: boolean; onToggle: () => void;
}) {
  return (
    <section className={`events-panel ${open ? "open" : ""}`} data-testid="events-panel" data-open={open ? "true" : "false"}>
      <button type="button" className="events-toggle" data-testid="events-toggle" onClick={onToggle} aria-expanded={open}>
        <span>{open ? "▾" : "▸"} {t("events.title")}</span>
        <span className="muted">{t("events.summary", { events: events.length, healthy: modules.filter((m) => m.visual_status === "HEALTHY").length })}</span>
      </button>
      {open && (
        <div className="events-body">
          <div className="events-list" data-testid="events-list">
            {events.length === 0 && <p className="muted">{t("events.empty")}</p>}
            {events.map((e) => (
              <div key={e.event_id} className={`event sev-${e.severity}`} data-testid="event" data-type={e.type}>
                <span className="event-time">{formatTime(e.at)}</span>
                <span className="event-src">{e.source}</span>
                <span className="event-type" title={e.type}>{label("event_type", e.type)}</span>
                <span className="event-msg">{e.message}</span>
              </div>
            ))}
          </div>
          <table className="module-table" data-testid="events-module-table">
            <thead><tr>
              <th>{t("table.module")}</th><th>{t("table.catalog")}</th><th>{t("table.registered")}</th>
              <th>{t("table.lifecycle")}</th><th>{t("table.health")}</th><th>{t("table.status")}</th>
            </tr></thead>
            <tbody>
              {modules.map((m) => (
                <tr key={m.id}>
                  <td>{m.id} · {moduleName(m.id, m.name)}</td>
                  <td title={m.catalog_status}>{label("catalog_status", m.catalog_status)}</td>
                  <td>{m.registered ? t("common.yes") : t("common.no")}</td>
                  <td title={m.state ?? ""}>{label("lifecycle", m.state)}</td>
                  <td title={m.health ?? ""}>{label("health", m.health)}</td>
                  <td><span className={`badge st-${m.visual_status.toLowerCase()}`} title={m.visual_status}>{STATUS_META[m.visual_status].label}</span></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

// ---------------------------------------------------------------- assistant access (M02 portal lives elsewhere: ADR-017)
export function AssistantDrawer({ open, onClose, safetyMode, assistantStatus, portalUrl }: {
  open: boolean; onClose: () => void; safetyMode: string | null; assistantStatus: ModuleView["visual_status"] | null;
  portalUrl?: string | null;
}) {
  if (!open) return null;
  const required = ["M07", "M14"].map((id) => `${moduleName(id)} (${id})`).join(", ");
  const status = assistantStatus ?? "UNKNOWN";
  const operational = status === "HEALTHY" && !!portalUrl;
  const port = portalUrl ? (new URL(portalUrl).port || "80") : "";
  return (
    <div className="drawer-backdrop" onClick={onClose}>
      <aside className="drawer" data-testid="assistant-drawer" role="dialog" aria-modal="true" aria-label={t("assistant.title")}
             onClick={(e) => e.stopPropagation()}>
        <div className="card-head">
          <h2>{t("assistant.title")}</h2>
          <button type="button" className="icon-btn" data-testid="assistant-close" onClick={onClose} aria-label={t("common.close")}>✕</button>
        </div>
        <span className={`badge st-${status.toLowerCase()}`} data-testid="assistant-status" data-status={status}>
          M02 · {STATUS_META[status].label}
        </span>
        {status === "NOT_IMPLEMENTED" && <p>{t("assistant.notImplemented")}</p>}
        {status !== "NOT_IMPLEMENTED" && !operational && <p data-testid="assistant-not-operational">{t("assistant.notOperational")}</p>}
        {operational && (
          <>
            <p>{t("assistant.portalAvailable")}</p>
            <a className="portal-link" data-testid="assistant-portal-link" href={portalUrl!} target="_blank" rel="noopener noreferrer">
              {t("assistant.open")} ↗
            </a>
            <p className="muted small">{t("assistant.portalHint", { port })}</p>
          </>
        )}
        <ul className="muted">
          <li>{t("assistant.uploads")} <b>{t("assistant.uploadsValue")}</b>.</li>
          <li>{t("assistant.agents")} <b>{t("assistant.agentsValue", { mode: safetyMode ? label("safety_mode", safetyMode) : t("assistant.unknownMode") })}</b>.</li>
          <li>{t("assistant.requires", { modules: required })}</li>
        </ul>
      </aside>
    </div>
  );
}

