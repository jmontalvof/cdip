import { t } from "../i18n";
import { MENU, THEMES, featureOf, routeHash, type ThemeId, type View } from "../logic";
import type { Conversation, PortalStatus, User } from "../types";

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

export function ThemeSwitch({ theme, onTheme }: { theme: ThemeId; onTheme: (t: ThemeId) => void }) {
  return (
    <div className="theme-switch" role="radiogroup" aria-label={t("theme.group")}>
      {THEMES.map((th) => (
        <button key={th.id} type="button" role="radio" aria-checked={theme === th.id} data-testid={`theme-${th.id}`}
                className={theme === th.id ? "active" : ""} onClick={() => onTheme(th.id)}>{t(th.label)}</button>
      ))}
    </div>
  );
}

export function TopBar({ user, theme, onTheme, onToggleNav, onLogout }: {
  user: User | null; theme: ThemeId; onTheme: (t: ThemeId) => void; onToggleNav: () => void; onLogout: () => void;
}) {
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
      <ThemeSwitch theme={theme} onTheme={onTheme} />
      {user && (
        <div className="user-box" data-testid="user-box">
          <span className="avatar" aria-hidden="true">{(user.display_name || user.username).slice(0, 1).toUpperCase()}</span>
          <span className="user-name" data-testid="user-name">{user.display_name || user.username}</span>
          <button type="button" className="btn ghost small" data-testid="logout" onClick={onLogout}>{t("session.logout")}</button>
        </div>
      )}
    </header>
  );
}

export function Sidebar({ current, open, status, conversations, activeConversation, onNavigate }: {
  current: View; open: boolean; status: PortalStatus | null; conversations: Conversation[]; activeConversation: string | null;
  onNavigate: (hash: string) => void;
}) {
  return (
    <nav className={`nav ${open ? "open" : "collapsed"}`} data-testid="nav" data-open={open ? "true" : "false"} aria-label={t("nav.aria")}>
      {MENU.map((m) => {
        const f = m.feature ? featureOf(status, m.feature) : null;
        const down = f !== null && status !== null && status.availability_checked && !f.available;
        return (
          <a key={m.view} href={routeHash(m.view)} data-testid={`nav-${m.view}`} data-available={down ? "false" : "true"}
             className={`nav-item ${m.view === "chat" ? "primary" : ""} ${current === m.view ? "active" : ""}`}
             aria-current={current === m.view ? "page" : undefined}
             title={down ? t("nav.unavailable") : undefined}
             onClick={(e) => { e.preventDefault(); onNavigate(routeHash(m.view)); }}>
            <span className="nav-icon" aria-hidden="true">{m.icon}</span>
            <span className="nav-label">{t(m.label)}</span>
            {down && <span className="pill pill-not_available">{t("nav.unavailable_short")}</span>}
          </a>
        );
      })}
      {conversations.length > 0 && (
        <div className="nav-group" data-testid="nav-recent">
          <div className="nav-section">{t("nav.recent")}</div>
          {conversations.slice(0, 12).map((c) => (
            <a key={c.id} href={routeHash("chat", c.id)} className={`nav-item recent ${activeConversation === c.id ? "active" : ""}`}
               data-testid="nav-conversation" onClick={(e) => { e.preventDefault(); onNavigate(routeHash("chat", c.id)); }}>
              <span className="nav-label">{c.title}</span>
            </a>
          ))}
        </div>
      )}
    </nav>
  );
}

export function Notice({ kind = "info", children, testId }: { kind?: "info" | "error" | "ok" | "warn"; children: React.ReactNode; testId?: string }) {
  return <div className={`notice notice-${kind}`} role={kind === "error" ? "alert" : "status"} data-testid={testId}>{children}</div>;
}

export function Progress({ value, testId }: { value: number; testId?: string }) {
  const v = Math.max(0, Math.min(100, Math.round(value)));
  return (
    <div className="progress" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={v} data-testid={testId} data-value={v}>
      <div className="progress-bar" style={{ width: `${v}%` }} />
    </div>
  );
}
