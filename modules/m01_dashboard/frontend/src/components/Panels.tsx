import type { DashboardEvent, Indicator, ModuleView, Overview } from "../types";
import { REFRESH_MAX, REFRESH_MIN, STATUS_META, THEMES, formatTime, type ThemeId } from "../logic";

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
}

export function TopBar(p: TopBarProps) {
  const core = p.overview?.core;
  const link = p.error ? "error" : core?.reachable ? "ok" : core ? "error" : "pending";
  return (
    <header className="topbar">
      <button type="button" className="icon-btn" data-testid="toggle-sidebar" aria-label="Mostrar u ocultar menú" onClick={p.onToggleSidebar}>☰</button>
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
        {link === "ok" ? `M00 conectado · ${core?.latency_ms ?? "—"} ms` : link === "pending" ? "Conectando…" : "M00 no disponible"}
      </div>
      <label className="refresh-control">
        <span>Actualización</span>
        <select data-testid="refresh-select" value={p.refresh} onChange={(e) => p.onRefresh(Number(e.target.value))}>
          {Array.from({ length: REFRESH_MAX - REFRESH_MIN + 1 }, (_, i) => i + REFRESH_MIN).map((s) => (
            <option key={s} value={s}>{s} s</option>
          ))}
        </select>
        <button type="button" className="icon-btn" data-testid="pause" aria-pressed={p.paused} onClick={p.onPause}
                title={p.paused ? "Reanudar actualización" : "Pausar actualización"}>{p.paused ? "▶" : "⏸"}</button>
      </label>
      <div className="last-update" data-testid="last-update">Actualizado {formatTime(p.lastUpdate)}</div>
      <div className="theme-switch" role="radiogroup" aria-label="Tema visual">
        {THEMES.map((t) => (
          <button key={t.id} type="button" role="radio" aria-checked={p.theme === t.id} data-testid={`theme-${t.id}`}
                  className={p.theme === t.id ? "active" : ""} onClick={() => p.onTheme(t.id)}>{t.label}</button>
        ))}
      </div>
      <button type="button" className="assistant-btn" data-testid="assistant-open" onClick={p.onAssistant}>
        <span>Cognitive Assistant</span><span className="badge st-not_implemented">M02 · NOT_IMPLEMENTED</span>
      </button>
    </header>
  );
}

// ---------------------------------------------------------------- sidebar
export function Sidebar({ modules, open, current, onNavigate }: {
  modules: ModuleView[]; open: boolean; current: string; onNavigate: (hash: string) => void;
}) {
  return (
    <nav className={`sidebar ${open ? "open" : "collapsed"}`} data-testid="sidebar" data-open={open ? "true" : "false"} aria-label="Módulos">
      <a href="#/" className={`nav-item ${current === "dashboard" ? "active" : ""}`} data-testid="nav-dashboard"
         onClick={(e) => { e.preventDefault(); onNavigate("#/"); }}>
        <span className="nav-icon">◎</span><span className="nav-label">Panel principal</span>
      </a>
      <div className="nav-section">Catálogo de módulos</div>
      {modules.map((m) => (
        <a key={m.id} href={`#/module/${m.id}`} data-testid={`nav-${m.id}`} title={`${m.id} · ${m.name} — ${STATUS_META[m.visual_status].label}`}
           className={`nav-item ${current === m.id ? "active" : ""}`}
           onClick={(e) => { e.preventDefault(); onNavigate(`#/module/${m.id}`); }}>
          <span className="dot" style={{ background: `var(${STATUS_META[m.visual_status].cssVar})` }} />
          <span className="nav-id">{m.id}</span><span className="nav-label">{m.name}</span>
        </a>
      ))}
    </nav>
  );
}

// ---------------------------------------------------------------- indicators
const CATEGORY_LABEL: Record<string, string> = {
  documental: "Documental", vectorial: "Vectorial", cognitivo: "Cognitivo", seguridad: "Seguridad", servicios: "Servicios", recursos: "Recursos",
};

export function IndicatorCards({ indicators }: { indicators: Indicator[] }) {
  return (
    <section className="indicators" data-testid="indicators" aria-label="Indicadores">
      {indicators.map((i) => (
        <article key={i.key} className={`indicator cat-${i.category} ind-${i.status.toLowerCase()}`} data-testid={`indicator-${i.key}`}
                 data-status={i.status} title={`Fuente: ${i.source}`}>
          <div className="indicator-top">
            <span className="indicator-cat">{CATEGORY_LABEL[i.category] ?? i.category}</span>
            <span className="indicator-provider">{i.provider_module}</span>
          </div>
          <div className="indicator-label">{i.label}</div>
          {i.status === "AVAILABLE" && i.value !== null ? (
            <div className="indicator-value" data-testid={`indicator-value-${i.key}`}>
              {String(i.value)}{i.unit ? <small> {i.unit}</small> : null}
            </div>
          ) : (
            <div className="indicator-value none"><span className={`badge ${i.status === "NOT_IMPLEMENTED" ? "st-not_implemented" : "st-degraded"}`}>{i.status}</span></div>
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
      <h2>Estado de módulos y servicios</h2>
      <div className="kv">
        <span>Plataforma</span><b data-testid="services-overall">{overview.services ? overview.services.overall.toUpperCase() : "SIN DATOS"}</b>
        <span>M00 Core</span><b>{overview.core.reachable ? `${overview.core.status} · ${overview.core.latency_ms ?? "—"} ms` : "no accesible"}</b>
        <span>Registro de M01</span><b data-testid="registration-status">{overview.registration.status}</b>
      </div>
      <h3>Seguridad</h3>
      {s ? (
        <div className="kv">
          <span>Modo</span><b className={s.mode === "fail_closed" ? "warn" : ""} data-testid="safety-mode">{s.mode.toUpperCase()}</b>
          <span>Ejecución de agentes</span><b>{s.agent_execution_allowed ? "permitida" : "denegada"}</b>
          <span>Decisión por defecto</span><b>{s.default_policy_decision}</b>
          <span>Contenido recuperado</span><b>{s.retrieved_content_trust}</b>
          <span>Cargas documentales</span><b>deshabilitadas</b>
        </div>
      ) : <p className="muted">Sin datos de M00.</p>}
      <h3>Recursos (cdip-m01)</h3>
      {self ? (
        <div className="kv" data-testid="resources-self">
          <span>Memoria</span><b>{(self.memory_bytes / 1048576).toFixed(1)} MiB{self.memory_limit_bytes ? ` / ${(self.memory_limit_bytes / 1048576).toFixed(0)} MiB` : ""}</b>
          <span>CPU</span><b>{self.cpu_percent === null ? "midiendo…" : `${self.cpu_percent} %`}</b>
          <span>Procesos</span><b>{self.pids ?? "—"}</b>
        </div>
      ) : <p className="muted">Lectura de cgroup no habilitada.</p>}
      <p className="muted small">Plataforma: {overview.resources.platform.status} — {overview.resources.platform.detail}</p>
      <h3>Módulos</h3>
      <ul className="module-list">
        {overview.modules.map((m) => (
          <li key={m.id} data-testid={`status-${m.id}`} data-status={m.visual_status}>
            <span className="dot" style={{ background: `var(${STATUS_META[m.visual_status].cssVar})` }} />
            <span className="nav-id">{m.id}</span><span className="grow">{m.name}</span>
            <span className={`badge st-${m.visual_status.toLowerCase()}`}>{STATUS_META[m.visual_status].label}</span>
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
        <span>{open ? "▾" : "▸"} Actividad y eventos</span>
        <span className="muted">{events.length} eventos · {modules.filter((m) => m.visual_status === "HEALTHY").length} módulos operativos</span>
      </button>
      {open && (
        <div className="events-body">
          <div className="events-list" data-testid="events-list">
            {events.length === 0 && <p className="muted">Sin eventos registrados.</p>}
            {events.map((e) => (
              <div key={e.event_id} className={`event sev-${e.severity}`} data-testid="event">
                <span className="event-time">{formatTime(e.at)}</span>
                <span className="event-src">{e.source}</span>
                <span className="event-type">{e.type}</span>
                <span className="event-msg">{e.message}</span>
              </div>
            ))}
          </div>
          <table className="module-table" data-testid="events-module-table">
            <thead><tr><th>Módulo</th><th>Catálogo</th><th>Registro</th><th>Ciclo de vida</th><th>Salud</th><th>Estado</th></tr></thead>
            <tbody>
              {modules.map((m) => (
                <tr key={m.id}>
                  <td>{m.id} · {m.name}</td><td>{m.catalog_status}</td><td>{m.registered ? "sí" : "no"}</td>
                  <td>{m.state ?? "—"}</td><td>{m.health ?? "—"}</td>
                  <td><span className={`badge st-${m.visual_status.toLowerCase()}`}>{STATUS_META[m.visual_status].label}</span></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

// ---------------------------------------------------------------- assistant (M02 placeholder)
export function AssistantDrawer({ open, onClose, safetyMode }: { open: boolean; onClose: () => void; safetyMode: string | null }) {
  if (!open) return null;
  return (
    <div className="drawer-backdrop" onClick={onClose}>
      <aside className="drawer" data-testid="assistant-drawer" role="dialog" aria-modal="true" aria-label="Cognitive Assistant"
             onClick={(e) => e.stopPropagation()}>
        <div className="card-head">
          <h2>Cognitive Assistant</h2>
          <button type="button" className="icon-btn" data-testid="assistant-close" onClick={onClose} aria-label="Cerrar">✕</button>
        </div>
        <span className="badge st-not_implemented">M02 · NOT_IMPLEMENTED</span>
        <p>El asistente cognitivo (M02) todavía no está implementado. Este acceso está preparado para su futura integración.</p>
        <ul className="muted">
          <li>Carga de documentos: <b>deshabilitada</b>.</li>
          <li>Ejecución de agentes: <b>denegada</b> (modo de seguridad {safetyMode ? safetyMode.toUpperCase() : "desconocido"}).</li>
          <li>Requiere M02, M09 (Harness), M10 (Guardrails) y M14 (IAM) operativos.</li>
        </ul>
      </aside>
    </div>
  );
}
