import { useCallback, useEffect, useRef, useState } from "react";
import { admin, api, UNAUTHENTICATED_EVENT } from "./api";
import { AdminLogin, AdminMenu, AiView, AuditView, MonitoringView, ProcessingView, ServicesView, SettingsView, StorageView, UsersView } from "./components/Admin";
import { ModuleGraph } from "./components/ModuleGraph";
import { ModuleDetail } from "./components/ModuleDetail";
import { AssistantDrawer, EventsPanel, IndicatorCards, StatusPanel, TopBar } from "./components/Panels";
import { clampRefresh, normalizeTheme, routeFromHash, type ThemeId } from "./logic";
import { t } from "./i18n";
import type { AdminUser, DashboardEvent, Overview, PlatformMetrics } from "./types";

const store = {
  get: (k: string) => { try { return window.localStorage.getItem(k); } catch { return null; } },
  set: (k: string, v: string) => { try { window.localStorage.setItem(k, v); } catch { /* private mode */ } },
};

/** Administration panel: only administrators (M14 session) get past the login. */
export function App() {
  const [user, setUser] = useState<AdminUser | null>(null);
  const [checking, setChecking] = useState(true);
  const [theme, setTheme] = useState<ThemeId>(() => normalizeTheme(store.get("cdip.theme")));
  useEffect(() => { document.documentElement.dataset.theme = theme; store.set("cdip.theme", theme); }, [theme]);
  useEffect(() => {
    admin.session().then(setUser).catch(() => setUser(null)).finally(() => setChecking(false));
    const onUnauth = () => setUser(null);
    window.addEventListener(UNAUTHENTICATED_EVENT, onUnauth);
    return () => window.removeEventListener(UNAUTHENTICATED_EVENT, onUnauth);
  }, []);
  if (checking) return <div className="login-wrap" data-testid="loading">{t("app.loading")}</div>;
  if (!user) return <AdminLogin onLogin={setUser} />;
  return <Panel user={user} theme={theme} setTheme={setTheme} onLogout={async () => { await admin.logout().catch(() => undefined); setUser(null); }} />;
}

function Panel({ user, theme, setTheme, onLogout }: { user: AdminUser; theme: ThemeId; setTheme: (t: ThemeId) => void; onLogout: () => void }) {
  const [refresh, setRefresh] = useState<number>(() => clampRefresh(store.get("cdip.refresh"), 5));
  const [paused, setPaused] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(() => store.get("cdip.sidebar") !== "closed");
  const [eventsOpen, setEventsOpen] = useState(() => store.get("cdip.events") === "open");
  const [assistantOpen, setAssistantOpen] = useState(false);
  const [route, setRoute] = useState(() => routeFromHash(window.location.hash));
  const [overview, setOverview] = useState<Overview | null>(null);
  const [metrics, setMetrics] = useState<PlatformMetrics | null>(null);
  const [events, setEvents] = useState<DashboardEvent[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [lastUpdate, setLastUpdate] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const [portalUrl, setPortalUrl] = useState<string | null>(null);
  const inFlight = useRef(false);

  useEffect(() => { store.set("cdip.refresh", String(refresh)); }, [refresh]);
  useEffect(() => { store.set("cdip.sidebar", sidebarOpen ? "open" : "closed"); }, [sidebarOpen]);
  useEffect(() => { store.set("cdip.events", eventsOpen ? "open" : "closed"); }, [eventsOpen]);
  useEffect(() => {
    const onHash = () => setRoute(routeFromHash(window.location.hash));
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);
  useEffect(() => { api.config().then((c) => setPortalUrl(c.assistant_portal_url ?? null)).catch(() => setPortalUrl(null)); }, []);

  const load = useCallback(async () => {
    if (inFlight.current) return;  // never overlap refreshes (stable cadence even with slow sources)
    inFlight.current = true;
    try {
      const [ov, ev, m] = await Promise.all([api.overview(), api.events(100), admin.metrics().catch(() => null)]);
      setOverview(ov);
      setEvents(ev.events);
      if (m) setMetrics(m);
      setError(null);
      setLastUpdate(new Date().toISOString());
      setTick((x) => x + 1);
    } catch (e) {
      setError((e as Error).message); // keep the last real snapshot visible, flagged as stale
    } finally {
      inFlight.current = false;
    }
  }, []);

  // Auto-refresh: 1–10 s, configurable, pausable.
  useEffect(() => {
    void load();
    if (paused) return;
    const id = window.setInterval(() => void load(), refresh * 1000);
    return () => window.clearInterval(id);
  }, [load, refresh, paused]);

  const navigate = (hash: string) => { window.location.hash = hash; setRoute(routeFromHash(hash)); };
  const currentModule = route.view === "module" ? overview?.modules.find((m) => m.id === route.id) : undefined;
  const menuCurrent = route.view === "dashboard" ? "" : route.view === "module" ? "servicios" : route.view;

  return (
    <div className={`app ${sidebarOpen ? "" : "sidebar-collapsed"} ${eventsOpen ? "events-open" : ""}`} data-testid="app" data-refresh={refresh}
         data-paused={paused ? "true" : "false"} data-tick={tick} data-route={route.view}>
      <TopBar overview={overview} theme={theme} onTheme={setTheme} refresh={refresh}
              onRefresh={(s) => setRefresh(clampRefresh(s))} paused={paused} onPause={() => setPaused((p) => !p)}
              lastUpdate={lastUpdate} error={error} onToggleSidebar={() => setSidebarOpen((o) => !o)}
              onAssistant={() => setAssistantOpen(true)} user={user} onLogout={onLogout} />
      <AdminMenu current={menuCurrent} open={sidebarOpen} onNavigate={navigate} overview={overview} />
      <main className="content">
        {error && (
          <div className="banner error" data-testid="stale-banner">
            {t("app.stale", { error })} {overview ? t("app.staleKept") : ""}
          </div>
        )}
        {!overview && !error && <div className="banner" data-testid="loading">{t("app.loading")}</div>}
        {overview && route.view === "dashboard" && (
          <>
            {/* The module graph comes first so it is always fully visible, also with the events panel open */}
            <div className="main-grid">
              <ModuleGraph modules={overview.modules} onSelect={(id) => navigate(`#/module/${id}`)} />
              <StatusPanel overview={overview} />
            </div>
            <IndicatorCards indicators={overview.indicators} />
          </>
        )}
        {overview && route.view === "module" && currentModule && (
          <ModuleDetail module={currentModule} tick={tick} onBack={() => navigate("#/servicios")} />
        )}
        {route.view === "servicios" && <ServicesView overview={overview} metrics={metrics} onNavigate={navigate} />}
        {route.view === "almacenamiento" && <StorageView metrics={metrics} />}
        {route.view === "procesamiento" && <ProcessingView metrics={metrics} />}
        {route.view === "ia" && <AiView metrics={metrics} />}
        {route.view === "usuarios" && <UsersView />}
        {route.view === "monitorizacion" && <MonitoringView metrics={metrics} overview={overview} />}
        {route.view === "auditoria" && <AuditView events={events} />}
        {route.view === "configuracion" && <SettingsView user={user} theme={theme} onTheme={setTheme} refresh={refresh} onRefresh={(s) => setRefresh(clampRefresh(s))} />}
      </main>
      <EventsPanel events={events} modules={overview?.modules ?? []} open={eventsOpen} onToggle={() => setEventsOpen((o) => !o)} />
      <AssistantDrawer open={assistantOpen} onClose={() => setAssistantOpen(false)} safetyMode={overview?.safety?.mode ?? null}
                      assistantStatus={overview?.modules.find((m) => m.id === "M02")?.visual_status ?? null}
                      portalUrl={portalUrl} />
    </div>
  );
}
