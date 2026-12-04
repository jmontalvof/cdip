// Centralised i18n for the M02 portal (ADR-018: es-ES only, no language selector).
// Single source of truth shared with nothing outside M02: modules/m02_cognitive_assistant/i18n/es-ES.json
// (copied to /i18n in the Docker build; same relative path locally).
import dictionary from "../../../i18n/es-ES.json";
import type { FeatureKey, FeatureStatus, Reason } from "../types";

export const LOCALE = "es-ES";
export type UiKey = keyof typeof dictionary.ui;

const ui: Record<string, string> = dictionary.ui;
const features = dictionary.features as Record<FeatureKey, { title: string; nav: string; description: string }>;

export function t(key: UiKey, params: Record<string, string | number> = {}): string {
  return ui[key].replace(/\{(\w+)\}/g, (_, name: string) => (name in params ? String(params[name]) : `{${name}}`));
}

export function featureText(key: FeatureKey): { title: string; nav: string; description: string } {
  return features[key];
}

export function statusLabel(status: FeatureStatus): string {
  return dictionary.status[status];
}

export function reasonText(reason: Reason): string {
  return reason ? dictionary.reason[reason] : "";
}

export function formatTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "—" : d.toLocaleTimeString(LOCALE, { hour12: false });
}
