// Pure, unit-tested portal logic: routes, navigation groups, themes and availability lookups.
import { t } from "./i18n";
import type { Feature, FeatureKey, PortalStatus } from "./types";

// ---------------------------------------------------------------- routes (Spanish slugs; feature keys stay internal)
export const ROUTES: Record<string, FeatureKey> = {
  conversacion: "new_conversation", historial: "conversation_history", documentos: "my_documents",
  biblioteca: "document_library", visor: "document_viewer", progreso: "processing_progress", buscar: "search",
  comparar: "compare_documents", investigar: "research", referencias: "references", informes: "my_reports",
};
export const SLUG: Record<string, string> = Object.fromEntries(Object.entries(ROUTES).map(([slug, key]) => [key, slug]));
export const DEFAULT_ROUTE: FeatureKey = "new_conversation";

export function routeFromHash(hash: string): FeatureKey {
  const m = /^#\/([a-z]+)$/.exec(hash);
  return (m && ROUTES[m[1]]) || DEFAULT_ROUTE;
}

export function hashFor(key: FeatureKey): string {
  return `#/${SLUG[key] ?? SLUG[DEFAULT_ROUTE]}`;
}

// ---------------------------------------------------------------- navigation (no technical catalogue: user tasks only)
export const NAV_GROUPS: { title: string; items: FeatureKey[] }[] = [
  { title: t("nav.group.conversations"), items: ["conversation_history"] },
  { title: t("nav.group.documents"), items: ["my_documents", "document_library", "document_viewer", "processing_progress"] },
  { title: t("nav.group.analysis"), items: ["search", "compare_documents", "research", "references"] },
  { title: t("nav.group.reports"), items: ["my_reports"] },
];

// ---------------------------------------------------------------- themes
export const THEMES = [
  { id: "light", label: t("theme.light") },
  { id: "dark", label: t("theme.dark") },
  { id: "tech", label: t("theme.tech") },
] as const;
export type ThemeId = (typeof THEMES)[number]["id"];

export function normalizeTheme(value: unknown): ThemeId {
  return THEMES.some((th) => th.id === value) ? (value as ThemeId) : "tech";
}

// ---------------------------------------------------------------- availability
/** A feature not reported by the backend is treated as unknown: never assumed available. */
export function featureOf(status: PortalStatus | null, key: FeatureKey): Feature {
  return status?.features.find((f) => f.key === key)
    ?? { key, status: "UNKNOWN", available: false, reason: "platform_unreachable" };
}
