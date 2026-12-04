import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api";
import { Nav, TopBar } from "./components/Shell";
import { ConversationView, SectionView, SidePanel } from "./components/Views";
import { t } from "./i18n";
import { hashFor, normalizeTheme, routeFromHash, type ThemeId } from "./logic";
import type { FeatureKey, PortalStatus } from "./types";

const REFRESH_MS = 15000;
const store = {
  get: (k: string) => { try { return window.localStorage.getItem(k); } catch { return null; } },
  set: (k: string, v: string) => { try { window.localStorage.setItem(k, v); } catch { /* private mode */ } },
};

export function App() {
  const [theme, setTheme] = useState<ThemeId>(() => normalizeTheme(store.get("cdip.portal.theme")));
  const [navOpen, setNavOpen] = useState(() => store.get("cdip.portal.nav") !== "closed");
  const [route, setRoute] = useState<FeatureKey>(() => routeFromHash(window.location.hash));
  const [status, setStatus] = useState<PortalStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const inFlight = useRef(false);

  useEffect(() => { document.documentElement.dataset.theme = theme; store.set("cdip.portal.theme", theme); }, [theme]);
  useEffect(() => { store.set("cdip.portal.nav", navOpen ? "open" : "closed"); }, [navOpen]);
  useEffect(() => {
    const onHash = () => setRoute(routeFromHash(window.location.hash));
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  const load = useCallback(async () => {
    if (inFlight.current) return;
    inFlight.current = true;
    try {
      setStatus(await api.portal());
      setError(null);
      setTick((n) => n + 1);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      inFlight.current = false;
    }
  }, []);

  useEffect(() => {
    void load();
    const id = window.setInterval(() => void load(), REFRESH_MS);
    return () => window.clearInterval(id);
  }, [load]);

  const navigate = (key: FeatureKey) => { window.location.hash = hashFor(key); setRoute(key); };

  return (
    <div className={`app ${navOpen ? "" : "nav-collapsed"}`} data-testid="app" data-tick={tick} data-route={route}>
      <TopBar status={status} error={error} theme={theme} onTheme={setTheme} onToggleNav={() => setNavOpen((o) => !o)} />
      <Nav current={route} status={status} open={navOpen} onNavigate={navigate} />
      <main className="content">
        <div className="banner" data-testid="preparation-banner">
          <strong>{t("banner.title")}.</strong> {t("banner.text")}
        </div>
        {error && <div className="banner error" data-testid="load-error">{t("error.load", { error })}</div>}
        {route === "new_conversation" ? <ConversationView status={status} /> : <SectionView featureKey={route} status={status} />}
      </main>
      <SidePanel status={status} />
    </div>
  );
}
