// Pure, unit-tested portal logic: routing, menu, themes, formatting and conversions. No DOM, no network.
import { t, type UiKey } from "./i18n";
import type { Citation, Feature, FeatureKey, FileFormat, Locator, PortalStatus, Processing } from "./types";

// ---------------------------------------------------------------- routes (Spanish slugs)
export type View = "chat" | "historial" | "documentos" | "cargar" | "visor" | "editor" | "versiones" | "comparar" |
  "informes" | "configuracion";
export interface Route { view: View; id: string | null; params: Record<string, string> }

export const MENU: { view: View; label: UiKey; icon: string; feature: FeatureKey | null }[] = [
  { view: "chat", label: "menu.chat", icon: "＋", feature: "new_conversation" },
  { view: "historial", label: "menu.history", icon: "🕘", feature: "conversation_history" },
  { view: "documentos", label: "menu.documents", icon: "📁", feature: "my_documents" },
  { view: "cargar", label: "menu.upload", icon: "⬆", feature: "attach_pdf" },
  { view: "visor", label: "menu.viewer", icon: "👁", feature: "document_viewer" },
  { view: "editor", label: "menu.editor", icon: "✎", feature: "document_viewer" },
  { view: "versiones", label: "menu.versions", icon: "🗂", feature: "my_documents" },
  { view: "comparar", label: "menu.compare", icon: "⇄", feature: "compare_documents" },
  { view: "informes", label: "menu.reports", icon: "📊", feature: "my_reports" },
  { view: "configuracion", label: "menu.settings", icon: "⚙", feature: null },
];
const VIEWS = new Set<string>(MENU.map((m) => m.view));
const ID = /^[0-9a-fA-F-]{36}$/;

export function parseRoute(hash: string): Route {
  const m = /^#\/([a-z]+)(?:\/([0-9a-fA-F-]{36}))?(?:\?(.*))?$/.exec(hash);
  if (!m || !VIEWS.has(m[1])) return { view: "chat", id: null, params: {} };
  const params: Record<string, string> = {};
  for (const [k, v] of new URLSearchParams(m[3] ?? "")) params[k] = v;
  return { view: m[1] as View, id: m[2] ?? null, params };
}

export function routeHash(view: View, id?: string | null, params?: Record<string, string | number | undefined | null>): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params ?? {})) if (v !== undefined && v !== null && v !== "") q.set(k, String(v));
  const qs = q.toString();
  return `#/${view}${id ? `/${id}` : ""}${qs ? `?${qs}` : ""}`;
}

/** Citation links produced by the assistant (/documentos/{id}?version=v&pagina=p) open the page in the viewer. */
export function citationHash(c: Pick<Citation, "document_id" | "version" | "page" | "bbox" | "href" | "locator">): string {
  let id = c.document_id, version: number | string = c.version, page: number | string = c.page;
  const m = c.href ? /^\/documentos\/([0-9a-fA-F-]{36})\?version=(\d+)&pagina=(\d+)$/.exec(c.href) : null;
  if (m) [id, version, page] = [m[1], m[2], m[3]];
  if (!ID.test(id)) return routeHash("documentos");
  const b = c.bbox && c.bbox.length === 4 && c.bbox.every((n) => Number.isFinite(n)) ? c.bbox.map((n) => Math.round(n * 10) / 10).join(",") : undefined;
  // cited rows of a sheet, so the viewer can open the range itself
  const rows = c.locator?.range ? /^[A-Z]+(\d+):[A-Z]+(\d+)$/.exec(c.locator.range) : null;
  return routeHash("visor", id, { v: version, p: page, b, l: c.locator ? locatorText(c.locator, Number(page)) : undefined,
                                  r: rows ? rows[1] : undefined });
}

/** Where a fragment is, in the words of its format: «hoja Ventas, rango C2:C5», «diapositiva 3», «pág. 2»… */
export function locatorText(l: Locator | undefined, page: number): string {
  if (!l) return t("viewer.pageN", { p: page });
  switch (l.kind) {
    case "sheet": return t("locator.sheet", { sheet: l.sheet ?? "", range: l.range ?? "—" });
    case "records": return t("locator.records", { range: l.range ?? "—" });
    case "slide": return t("locator.slide", { n: l.slide ?? page });
    case "paragraphs": return t("locator.paragraphs", { a: l.paragraph_start ?? 1, b: l.paragraph_end ?? 1 });
    case "lines": return t("locator.lines", { a: l.line_start ?? 1, b: l.line_end ?? 1 });
    default: return t("locator.path", { path: l.path ?? "" });
  }
}

export const PDF_MEDIA = "application/pdf";
export const isPdf = (d: { current: { media_type?: string } | null }): boolean => (d.current?.media_type ?? PDF_MEDIA) === PDF_MEDIA;

// ---------------------------------------------------------------- accepted files (the list comes from the server)
const EXTENSIONS: Record<string, string[]> = { md: ["md", "markdown"] };
export const extensionsOf = (f: FileFormat): string[] => EXTENSIONS[f.format] ?? [f.format];
export const acceptList = (formats: FileFormat[]): string => formats.flatMap(extensionsOf).map((e) => `.${e}`).join(",");
export function formatOfName(name: string, formats: FileFormat[]): FileFormat | null {
  const ext = name.includes(".") ? name.split(".").pop()!.toLowerCase() : "";
  return formats.find((f) => extensionsOf(f).includes(ext)) ?? null;
}

/** Deep links typed or shared as /documentos/{id}?version=v&pagina=p are converted to the viewer route. */
export function pathToHash(pathname: string, search: string): string | null {
  const m = /^\/documentos\/([0-9a-fA-F-]{36})$/.exec(pathname);
  if (!m) return null;
  const q = new URLSearchParams(search);
  return routeHash("visor", m[1], { v: q.get("version"), p: q.get("pagina") });
}

export function parseBbox(value: string | undefined): [number, number, number, number] | null {
  if (!value) return null;
  const parts = value.split(",").map(Number);
  return parts.length === 4 && parts.every(Number.isFinite) ? [parts[0], parts[1], parts[2], parts[3]] : null;
}

// ---------------------------------------------------------------- themes
export const THEMES = [
  { id: "light", label: "theme.light" },
  { id: "dark", label: "theme.dark" },
  { id: "tech", label: "theme.tech" },
] as const;
export type ThemeId = (typeof THEMES)[number]["id"];
export function normalizeTheme(value: unknown): ThemeId {
  return THEMES.some((th) => th.id === value) ? (value as ThemeId) : "light";
}

// ---------------------------------------------------------------- availability (public, from /api/v1/portal)
export function featureOf(status: PortalStatus | null, key: FeatureKey): Feature {
  return status?.features.find((f) => f.key === key)
    ?? { key, status: "UNKNOWN", available: false, reason: "platform_unreachable" };
}

// ---------------------------------------------------------------- formatting
export function formatBytes(n: number | null | undefined): string {
  if (n === null || n === undefined || !Number.isFinite(n)) return "—";
  if (n < 1024) return `${n} B`;
  const units = ["KB", "MB", "GB"];
  let v = n / 1024, i = 0;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return `${v.toLocaleString("es-ES", { maximumFractionDigits: 1 })} ${units[i]}`;
}

export function formatDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "—" : d.toLocaleString("es-ES", { dateStyle: "short", timeStyle: "short", hour12: false });
}

export function shortHash(sha: string | null | undefined): string {
  return sha ? `${sha.slice(0, 12)}…` : "—";
}

/** Authors are stored as opaque subjects; the portal shows a neutral label, never internal identifiers. */
export function authorLabel(subject: string | null | undefined, me?: string): string {
  if (!subject) return "—";
  if (me && subject === me) return t("versions.you");
  const m = /^user:([0-9a-f]{8})/.exec(subject);
  return m ? t("versions.user", { id: m[1] }) : t("versions.system");
}

export function processingLabel(p: Processing | null | undefined): { key: UiKey; tone: "ok" | "busy" | "error" | "unknown" } {
  if (!p) return { key: "processing.unknown", tone: "unknown" };
  if (p.status === "ready") return { key: "processing.ready", tone: "ok" };
  if (p.status === "error") return { key: "processing.error", tone: "error" };
  if (p.status === "cancelled") return { key: "processing.cancelled", tone: "unknown" };
  if (p.status === "indexing") return { key: "processing.indexing", tone: "busy" };
  return { key: "processing.processing", tone: "busy" };
}

export function processingPercent(p: Processing | null | undefined): number {
  if (!p) return 0;
  if (p.status === "ready") return 100;
  const ex = p.stages.extraction?.progress ?? 0;
  const ix = p.stages.index?.status === "done" ? 100 : (p.stages.index?.progress ?? 0);
  return Math.max(0, Math.min(99, Math.round(ex * 0.5 + ix * 0.5)));
}

// ---------------------------------------------------------------- encoding
/** base64url of UTF-8 JSON (metadata headers of the repository). */
export function b64urlJson(obj: unknown): string {
  const bytes = new TextEncoder().encode(JSON.stringify(obj));
  let bin = "";
  for (const b of bytes) bin += String.fromCharCode(b);
  return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

// ---------------------------------------------------------------- page ranges ("1-3, 5, 7-9")
export function parseRanges(text: string, pages: number): [number, number][] | null {
  const out: [number, number][] = [];
  for (const part of text.split(",").map((s) => s.trim()).filter(Boolean)) {
    const m = /^(\d+)(?:\s*-\s*(\d+))?$/.exec(part);
    if (!m) return null;
    const a = Number(m[1]), b = Number(m[2] ?? m[1]);
    if (a < 1 || b < a || b > pages) return null;
    out.push([a, b]);
  }
  return out.length ? out : null;
}

export function moveItem(order: number[], index: number, delta: number): number[] {
  const j = index + delta;
  if (j < 0 || j >= order.length) return order;
  const next = order.slice();
  [next[index], next[j]] = [next[j], next[index]];
  return next;
}

// ---------------------------------------------------------------- answers
export function conversationTitle(question: string, prefix = ""): string {
  const clean = question.replace(/\s+/g, " ").trim();
  const title = `${prefix}${clean}`;
  return title.length > 80 ? `${title.slice(0, 77)}…` : title || t("chat.untitled");
}

export function reportMarkdown(title: string, content: string, citations: Citation[], generatedAt: Date): string {
  const lines = [`# ${title}`, "", `_${t("reports.generated", { date: generatedAt.toLocaleString("es-ES", { hour12: false }) })}_`, "", content.trim(), ""];
  if (citations.length) {
    lines.push(`## ${t("reports.sources")}`, "");
    for (const c of citations) lines.push(`${c.n}. ${c.title} — ${t("viewer.versionN", { v: c.version })}, ${locatorText(c.locator, c.page)}`);
  }
  return lines.join("\n") + "\n";
}

// ---------------------------------------------------------------- geometry (PDF user space <-> screen)
export type Rect = [number, number, number, number];
export function normRect(x0: number, y0: number, x1: number, y1: number): Rect {
  return [Math.min(x0, x1), Math.min(y0, y1), Math.max(x0, x1), Math.max(y0, y1)];
}

/** Merge selection rectangles that lie on the same text line (client rects of a DOM selection are per span). */
export function mergeLineRects(rects: Rect[]): Rect[] {
  const sorted = rects.filter((r) => r[2] - r[0] > 0.5 && r[3] - r[1] > 0.5).sort((a, b) => b[1] - a[1] || a[0] - b[0]);
  const out: Rect[] = [];
  for (const r of sorted) {
    const prev = out[out.length - 1];
    if (prev && Math.abs(prev[1] - r[1]) < 2 && Math.abs(prev[3] - r[3]) < 2 && r[0] <= prev[2] + 3) {
      prev[0] = Math.min(prev[0], r[0]); prev[2] = Math.max(prev[2], r[2]);
    } else out.push([...r] as Rect);
  }
  return out;
}

/** Users see the response mode ("Preciso", "Rápido"), never the technical model name. */
export function modelLabel(label: string): string {
  return label.replace(/\s*\(.*\)\s*$/, "").trim() || t("chat.model");
}
