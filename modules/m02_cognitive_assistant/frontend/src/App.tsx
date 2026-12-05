import { useCallback, useEffect, useState } from "react";
import { api, UNAUTHENTICATED_EVENT } from "./api";
import { CompareView, ReportsView, SettingsView } from "./components/Analysis";
import { ChatView, HistoryView } from "./components/Chat";
import { DocumentsView, UploadView, VersionsView } from "./components/Documents";
import { EditorView } from "./components/Editor";
import { Login } from "./components/Login";
import { Sidebar, TopBar } from "./components/Shell";
import { ViewerView } from "./components/Viewer";
import { t } from "./i18n";
import { normalizeTheme, parseRoute, pathToHash, type ThemeId } from "./logic";
import type { Conversation, PortalStatus, Session } from "./types";

const store = {
  get: (k: string) => { try { return window.localStorage.getItem(k); } catch { return null; } },
  set: (k: string, v: string) => { try { window.localStorage.setItem(k, v); } catch { /* private mode */ } },
};

export function App() {
  const [theme, setTheme] = useState<ThemeId>(() => normalizeTheme(store.get("cdip.portal.theme")));
  const [navOpen, setNavOpen] = useState(() => store.get("cdip.portal.nav") !== "closed" && window.innerWidth > 900);
  const [hash, setHash] = useState(() => {
    const deep = pathToHash(window.location.pathname, window.location.search);
    if (deep) { window.history.replaceState(null, "", `/${deep}`); return deep; }
    return window.location.hash;
  });
  const [session, setSession] = useState<Session | null>(null);
  const [checking, setChecking] = useState(true);
  const [status, setStatus] = useState<PortalStatus | null>(null);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [defaultModel, setDefaultModel] = useState<string | null>(() => store.get("cdip.portal.model"));
  const route = parseRoute(hash);

  useEffect(() => { document.documentElement.dataset.theme = theme; store.set("cdip.portal.theme", theme); }, [theme]);
  useEffect(() => { store.set("cdip.portal.nav", navOpen ? "open" : "closed"); }, [navOpen]);
  useEffect(() => {
    const onHash = () => setHash(window.location.hash);
    const onUnauth = () => setSession(null);
    window.addEventListener("hashchange", onHash);
    window.addEventListener(UNAUTHENTICATED_EVENT, onUnauth);
    return () => { window.removeEventListener("hashchange", onHash); window.removeEventListener(UNAUTHENTICATED_EVENT, onUnauth); };
  }, []);
  useEffect(() => {
    api.session().then(setSession).catch(() => setSession(null)).finally(() => setChecking(false));
    const load = () => api.portal().then(setStatus).catch(() => setStatus(null));
    void load();
    const id = window.setInterval(load, 30000);
    return () => window.clearInterval(id);
  }, []);
  const loadConversations = useCallback(() => {
    api.conversations().then((r) => setConversations(r.items)).catch(() => undefined);
  }, []);
  useEffect(() => { if (session) loadConversations(); }, [session, loadConversations]);

  const navigate = (h: string) => {
    if (window.location.hash === h) setHash(h); else window.location.hash = h;
    if (window.innerWidth <= 900) setNavOpen(false);
  };
  const logout = async () => { await api.logout().catch(() => undefined); setSession(null); setConversations([]); };

  if (checking) return <div className="login-wrap" data-testid="loading"><span className="spinner" /> {t("common.loading")}</div>;
  if (!session) return <Login onLogin={(s) => { setSession(s); }} />;

  const docsParam = route.params.docs ? route.params.docs.split(",").filter((x) => /^[0-9a-fA-F-]{36}$/.test(x)) : [];
  let content: React.ReactNode;
  switch (route.view) {
    case "historial": content = <HistoryView conversations={conversations} reload={loadConversations} navigate={navigate} />; break;
    case "documentos": content = <DocumentsView navigate={navigate} />; break;
    case "cargar": content = <UploadView navigate={navigate} />; break;
    case "visor": content = <ViewerView docId={route.id} params={route.params} navigate={navigate} />; break;
    case "editor": content = <EditorView docId={route.id} navigate={navigate} />; break;
    case "versiones": content = <VersionsView key={route.id ?? "none"} docId={route.id} navigate={navigate} />; break;
    case "comparar": content = <CompareView params={route.params} navigate={navigate} />; break;
    case "informes": content = <ReportsView conversations={conversations} onConversationsChanged={loadConversations} navigate={navigate} />; break;
    case "configuracion":
      content = <SettingsView session={session} theme={theme} onTheme={setTheme} defaultModel={defaultModel}
                              onDefaultModel={(m) => { setDefaultModel(m); store.set("cdip.portal.model", m); }} onLogout={() => void logout()} />;
      break;
    default:
      content = <ChatView key={`${route.id ?? "new"}-${docsParam.join(",")}`} conversationId={route.id} initialDocs={docsParam}
                          onConversationsChanged={loadConversations} navigate={navigate} defaultModel={defaultModel} />;
  }
  return (
    <div className={`app ${navOpen ? "" : "nav-collapsed"}`} data-testid="app" data-route={route.view}>
      <TopBar user={session.user} theme={theme} onTheme={setTheme} onToggleNav={() => setNavOpen((o) => !o)} onLogout={() => void logout()} />
      <Sidebar current={route.view} open={navOpen} status={status} conversations={conversations} activeConversation={route.view === "chat" ? route.id : null}
               onNavigate={navigate} />
      {navOpen && <div className="nav-backdrop" onClick={() => setNavOpen(false)} />}
      <main className="content">{content}</main>
    </div>
  );
}
