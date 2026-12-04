import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api";
import { ModuleGraph } from "./components/ModuleGraph";
import { ModuleDetail } from "./components/ModuleDetail";
import { AssistantDrawer, EventsPanel, IndicatorCards, Sidebar, StatusPanel, TopBar } from "./components/Panels";
import { clampRefresh, normalizeTheme, routeFromHash, type ThemeId } from "./logic";
import { t } from "./i18n";
import type { DashboardEvent, Overview } from "./types";

const store = {
  get: (k: string) => { try { return window.localStorage.getItem(k); } catch { return null; } },
  set: (k: string, v: string) => { try { window.localStorage.setItem(k, v); } catch { /* private mode */ } },
};

export function App() {
  const [theme, setTheme] = useState<ThemeId>(() => normalizeTheme(store.get("cdip.theme")));
  const [refresh, setRefresh] = useState<number>(() => clampRefresh(store.get("cdip.refresh"), 5));
  const [paused, setPaused] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(() => store.get("cdip.sidebar") !== "closed");
  const [eventsOpen, setEventsOpen] = useState(() => store.get("cdip.events") === "open");
  const [assistantOpen, setAssistantOpen] = useState(false);
  const [route, setRoute] = useState(() => routeFromHash(window.location.hash));
  const [overview, setOverview] = useState<Overview | null>(null);
  const [events, setEvents] = useState<DashboardEvent[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [lastUpdate, setLastUpdate] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const [portalUrl, setPortalUrl] = useState<string | null>(null);
  const inFlight = useRef(false);

  useEffect(() => { document.documentElement.dataset.theme = theme; store.set("cdip.theme", theme); }, [theme]);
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
    if (inFlight.current) return;
    inFlight.current = true;
    try {
      const [ov, ev] = await Promise.all([api.overview(), api.events(100)]);
      setOverview(ov);
      setEvents(ev.events);
      setError(null);
      setLastUpdate(new Date().toISOString());
      setTick((t) => t + 1);
    } catch (e) {
      setError((e as Error).message); // keep last real snapshot visible, flagged as stale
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

  return (
    <div className={`app ${sidebarOpen ? "" : "sidebar-collapsed"}`} data-testid="app" data-refresh={refresh}
         data-paused={paused ? "true" : "false"} data-tick={tick}>
      <TopBar overview={overview} theme={theme} onTheme={setTheme} refresh={refresh}
              onRefresh={(s) => setRefresh(clampRefresh(s))} paused={paused} onPause={() => setPaused((p) => !p)}
              lastUpdate={lastUpdate} error={error} onToggleSidebar={() => setSidebarOpen((o) => !o)}
              onAssistant={() => setAssistantOpen(true)} />
      <Sidebar modules={overview?.modules ?? []} open={sidebarOpen}
               current={route.view === "module" ? route.id : "dashboard"} onNavigate={navigate} />
      <main className="content">
        {error && (
          <div className="banner error" data-testid="stale-banner">
            {t("app.stale", { error })} {overview ? t("app.staleKept") : ""}
          </div>
        )}
        {!overview && !error && <div className="banner" data-testid="loading">{t("app.loading")}</div>}
        {overview && route.view === "dashboard" && (
          <>
            <IndicatorCards indicators={overview.indicators} />
            <div className="main-grid">
              <ModuleGraph modules={overview.modules} onSelect={(id) => navigate(`#/module/${id}`)} />
              <StatusPanel overview={overview} />
            </div>
          </>
        )}
        {overview && route.view === "module" && currentModule && (
          <ModuleDetail module={currentModule} tick={tick} onBack={() => navigate("#/")} />
        )}
      </main>
      <EventsPanel events={events} modules={overview?.modules ?? []} open={eventsOpen} onToggle={() => setEventsOpen((o) => !o)} />
      <AssistantDrawer open={assistantOpen} onClose={() => setAssistantOpen(false)} safetyMode={overview?.safety?.mode ?? null}
                      assistantStatus={overview?.modules.find((m) => m.id === "M02")?.visual_status ?? null}
                      portalUrl={portalUrl} />
    </div>
  );
}
