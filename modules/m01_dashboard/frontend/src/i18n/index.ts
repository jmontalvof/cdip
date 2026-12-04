// Centralised i18n for the M01 frontend (ADR-018: es-ES only, no language selector).
// Single source of truth shared with the M01 backend: modules/m01_dashboard/i18n/es-ES.json
// (copied to /i18n in the Docker build; same relative path locally). Never imported by other modules.
import dictionary from "../../../i18n/es-ES.json";

export const LOCALE = "es-ES";

type Ui = typeof dictionary.ui;
export type UiKey = keyof Ui;
type Values = typeof dictionary.values;
export type ValueGroup = keyof Values;

const ui: Record<string, string> = dictionary.ui;
const values = dictionary.values as unknown as Record<ValueGroup, Record<string, string>>;
const modules = dictionary.modules as Record<string, { name: string; short: string }>;

/** UI text by key, with {placeholder} interpolation. */
export function t(key: UiKey, params: Record<string, string | number> = {}): string {
  return ui[key].replace(/\{(\w+)\}/g, (_, name: string) => (name in params ? String(params[name]) : `{${name}}`));
}

/** Spanish label for a technical value. Unknown values are shown as-is: data is never hidden. */
export function label(group: ValueGroup, value: string | null | undefined, empty = "—"): string {
  if (value === null || value === undefined || value === "") return empty;
  return values[group][value] ?? value;
}

export function hasLabel(group: ValueGroup, value: string): boolean {
  return value in values[group];
}

/** Visible module name by ID (the M00 catalog keeps its technical names). */
export function moduleName(id: string, fallback?: string): string {
  return modules[id]?.name ?? fallback ?? id;
}

export function moduleShortName(id: string, fallback?: string): string {
  return modules[id]?.short ?? fallback ?? id;
}

/** Text written by M00 (lifecycle reasons, health details): known phrases translated, others quoted verbatim. */
export function m00Text(text: string | null | undefined): string {
  if (!text) return "";
  const exact = (dictionary.m00_phrases.exact as Record<string, string>)[text];
  if (exact) return exact;
  for (const p of dictionary.m00_phrases.patterns) {
    const re = new RegExp(p.match);
    if (re.test(text)) return text.replace(re, p.replace);
  }
  return `«${text}»`;
}

/** Display value of an indicator: technical codes (FAIL_CLOSED, OK…) translated, numbers in es-ES format. */
export function indicatorValue(value: number | string): string {
  if (typeof value === "number") return formatNumber(value);
  const code = value.toLowerCase();
  for (const group of ["safety_mode", "health"] as const) {
    if (hasLabel(group, code)) return label(group, code);
  }
  return value;
}

export function formatNumber(value: number, maxDecimals = 1): string {
  return new Intl.NumberFormat(LOCALE, { maximumFractionDigits: maxDecimals }).format(value);
}

export function formatTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "—" : d.toLocaleTimeString(LOCALE, { hour12: false });
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "—" : d.toLocaleString(LOCALE, { hour12: false });
}
