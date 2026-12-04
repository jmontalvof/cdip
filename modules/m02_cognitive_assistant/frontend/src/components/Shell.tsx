import { featureText, formatTime, statusLabel, t } from "../i18n";
import { NAV_GROUPS, THEMES, featureOf, hashFor, type ThemeId } from "../logic";
import type { FeatureKey, PortalStatus } from "../types";

export function Logo() {
  return (
    <svg className="logo" viewBox="0 0 40 40" aria-hidden="true">
      <rect width="40" height="40" rx="10" className="logo-bg" />
      <path d="M10 13h20v12H18l-6 5v-5h-2z" className="logo-bubble" />
      <circle cx="16" cy="19" r="1.8" className="logo-dot" /><circle cx="20" cy="19" r="1.8" className="logo-dot" />
      <circle cx="24" cy="19" r="1.8" className="logo-dot" />
    </svg>
  );
}

export function TopBar({ status, error, theme, onTheme, onToggleNav }: {
  status: PortalStatus | null; error: string | null; theme: ThemeId; onTheme: (t: ThemeId) => void; onToggleNav: () => void;
}) {
  const state = error || (status && !status.availability_checked) ? "unreachable" : status ? "checked" : "checking";
  return (
    <header className="topbar">
      <button type="button" className="icon-btn" data-testid="toggle-nav" aria-label={t("nav.toggle")} onClick={onToggleNav}>☰</button>
      <div className="brand">
        <Logo />
        <div>
          <div className="brand-line"><span className="brand-acronym" data-testid="brand-acronym">CDIP</span>
            <span className="brand-sub" data-testid="portal-title">{t("app.subtitle")}</span></div>
          <div className="brand-name" data-testid="brand-name">Cognitive Document Intelligence Platform</div>
        </div>
      </div>
      <div className="topbar-spacer" />
      <div className={`chip chip-${state}`} data-testid="availability-chip" data-state={state}>
        <span className="dot" />
        {state === "checked" && status
          ? `${t("status.summary", { available: status.summary.available, total: status.summary.total })} · ${t("status.checked", { time: formatTime(status.generated_at) })}`
          : state === "checking" ? t("status.checking") : t("status.unreachable")}
      </div>
      <div className="chip" data-testid="access-chip">🔒 {t("access.restricted")}</div>
      <div className="theme-switch" role="radiogroup" aria-label={t("theme.group")}>
        {THEMES.map((th) => (
          <button key={th.id} type="button" role="radio" aria-checked={theme === th.id} data-testid={`theme-${th.id}`}
                  className={theme === th.id ? "active" : ""} onClick={() => onTheme(th.id)}>{th.label}</button>
        ))}
      </div>
    </header>
  );
}

export function Nav({ current, status, open, onNavigate }: {
  current: FeatureKey; status: PortalStatus | null; open: boolean; onNavigate: (key: FeatureKey) => void;
}) {
  const item = (key: FeatureKey, primary = false) => {
    const f = featureOf(status, key);
    return (
      <a key={key} href={hashFor(key)} data-testid={`nav-${key}`} data-status={f.status}
         className={`nav-item ${primary ? "primary" : ""} ${current === key ? "active" : ""}`}
         aria-current={current === key ? "page" : undefined} title={statusLabel(f.status)}
         onClick={(e) => { e.preventDefault(); onNavigate(key); }}>
        <span className="nav-label">{primary ? `＋ ${featureText(key).nav}` : featureText(key).nav}</span>
        {!f.available && <span className={`pill pill-${f.status.toLowerCase()}`}>{statusLabel(f.status)}</span>}
      </a>
    );
  };
  return (
    <nav className={`nav ${open ? "open" : "collapsed"}`} data-testid="nav" data-open={open ? "true" : "false"} aria-label={t("nav.aria")}>
      {item("new_conversation", true)}
      {NAV_GROUPS.map((g) => (
        <div key={g.title} className="nav-group">
          <div className="nav-section">{g.title}</div>
          {g.items.map((k) => item(k))}
        </div>
      ))}
    </nav>
  );
}
