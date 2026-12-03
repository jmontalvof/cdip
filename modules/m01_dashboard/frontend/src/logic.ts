// Pure, unit-tested logic: status presentation, refresh clamping, themes, graph layout and viewport.
import type { VisualStatus } from "./types";

// ---------------------------------------------------------------- status
export const STATUS_META: Record<VisualStatus, { label: string; cssVar: string; description: string }> = {
  HEALTHY: { label: "Operativo", cssVar: "--st-green", description: "Operativo y saludable" },
  PROCESSING: { label: "En procesamiento", cssVar: "--st-blue", description: "Arrancando, registrándose o deteniéndose" },
  DEGRADED: { label: "Degradado", cssVar: "--st-yellow", description: "Responde con degradación o no registrado" },
  ERROR: { label: "Error", cssVar: "--st-red", description: "Fallo o sin respuesta" },
  NOT_IMPLEMENTED: { label: "NOT_IMPLEMENTED", cssVar: "--st-grey", description: "Pendiente de implementación" },
  UNKNOWN: { label: "Sin datos", cssVar: "--st-grey", description: "M00 no disponible: estado desconocido" },
};
export const STATUS_ORDER: VisualStatus[] = ["HEALTHY", "PROCESSING", "DEGRADED", "ERROR", "NOT_IMPLEMENTED", "UNKNOWN"];

// ---------------------------------------------------------------- refresh
export const REFRESH_MIN = 1;
export const REFRESH_MAX = 10;

export function clampRefresh(value: unknown, fallback = 5): number {
  const n = typeof value === "number" ? value : Number.parseInt(String(value), 10);
  if (!Number.isFinite(n)) return clampRefresh(fallback, 5);
  return Math.min(REFRESH_MAX, Math.max(REFRESH_MIN, Math.round(n)));
}

// ---------------------------------------------------------------- themes
export const THEMES = [
  { id: "light", label: "Claro" },
  { id: "dark", label: "Oscuro" },
  { id: "tech", label: "Azul tecnológico" },
] as const;
export type ThemeId = (typeof THEMES)[number]["id"];

export function normalizeTheme(value: unknown): ThemeId {
  return THEMES.some((t) => t.id === value) ? (value as ThemeId) : "tech";
}

// ---------------------------------------------------------------- graph layout
export interface NodePos { id: string; x: number; y: number; r: number; central: boolean }

export const GRAPH_SIZE = 760;
export const RING_RADIUS = 285;

/** M00 at the centre (exactly once); every other catalog module evenly distributed on a ring. */
export function layoutNodes(ids: string[]): NodePos[] {
  const unique = Array.from(new Set(ids));
  const core = unique.includes("M00") ? ["M00"] : [];
  const others = unique.filter((id) => id !== "M00").sort();
  const nodes: NodePos[] = core.map((id) => ({ id, x: 0, y: 0, r: 52, central: true }));
  others.forEach((id, i) => {
    const angle = -Math.PI / 2 + (2 * Math.PI * i) / Math.max(others.length, 1);
    nodes.push({ id, x: round(RING_RADIUS * Math.cos(angle)), y: round(RING_RADIUS * Math.sin(angle)), r: 34, central: false });
  });
  return nodes;
}

const round = (v: number) => Math.round(v * 100) / 100;

// ---------------------------------------------------------------- viewport (zoom / pan)
export interface Viewport { scale: number; tx: number; ty: number }
export const ZOOM_MIN = 0.4;
export const ZOOM_MAX = 4;
export const INITIAL_VIEW: Viewport = { scale: 1, tx: 0, ty: 0 };

/** Zoom by `factor` keeping the point (px, py) — in graph coordinates relative to the centre — fixed. */
export function zoomAt(view: Viewport, factor: number, px = 0, py = 0): Viewport {
  const scale = Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, view.scale * factor));
  const k = scale / view.scale;
  return { scale: round(scale), tx: round(px - (px - view.tx) * k), ty: round(py - (py - view.ty) * k) };
}

export function pan(view: Viewport, dx: number, dy: number): Viewport {
  return { ...view, tx: round(view.tx + dx), ty: round(view.ty + dy) };
}

// ---------------------------------------------------------------- misc
export function formatTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "—" : d.toLocaleTimeString("es-ES", { hour12: false });
}

export function routeFromHash(hash: string): { view: "dashboard" } | { view: "module"; id: string } {
  const m = /^#\/module\/(M\d{2})$/.exec(hash);
  return m ? { view: "module", id: m[1] } : { view: "dashboard" };
}
