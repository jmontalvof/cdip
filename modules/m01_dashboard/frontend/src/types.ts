// Types mirroring contract dashboard.overview@1.0.0 and dashboard.event@1.0.0 (owned by M01).

export type VisualStatus = "HEALTHY" | "PROCESSING" | "DEGRADED" | "ERROR" | "NOT_IMPLEMENTED" | "UNKNOWN";
export type IndicatorStatus = "AVAILABLE" | "NOT_IMPLEMENTED" | "UNAVAILABLE";
export type IndicatorCategory = "documental" | "vectorial" | "cognitivo" | "seguridad" | "servicios" | "recursos";

export interface ModuleView {
  id: string;
  name: string;
  slug: string;
  catalog_status: "implemented" | "planned" | "unknown";
  registered: boolean;
  state: string | null;
  health: string | null;
  visual_status: VisualStatus;
  detail: string;
}

export interface Indicator {
  key: string;
  label: string;
  category: IndicatorCategory;
  provider_module: string;
  status: IndicatorStatus;
  value: number | string | null;
  unit: string | null;
  detail?: string;
  source: string;
}

export interface SafetyView {
  mode: "fail_closed" | "enforced";
  agent_execution_allowed: boolean;
  default_policy_decision: string;
  retrieved_content_trust: string;
  providers: Record<string, { module_id: string; registered: boolean; state: string; available: boolean }>;
}

export interface Overview {
  platform: { name: string; acronym: string };
  generated_at: string;
  correlation_id: string;
  core: { reachable: boolean; status: string; latency_ms: number | null; error: string | null };
  registration: { status: string; detail: string; checked_at?: string | null };
  modules: ModuleView[];
  indicators: Indicator[];
  safety: SafetyView | null;
  services: { overall: string; registered: number; probed: number; not_deployed: number; by_status: Record<string, number> } | null;
  resources: {
    self: { memory_bytes: number; memory_limit_bytes: number | null; cpu_percent: number | null; pids: number | null; source: string } | null;
    platform: { status: string; detail: string };
  };
  refresh: { min_s: 1; max_s: 10; default_s: number };
}

export interface DashboardEvent {
  event_id: string;
  at: string;
  type: string;
  module_id: string | null;
  severity: "info" | "warning" | "error";
  message: string;
  source: "M00" | "M01";
}

export interface ModuleDetailResponse {
  module: ModuleView;
  registry: {
    version: string;
    criticality: string;
    capabilities: string[];
    issues: string[];
    history: { at: string; from: string; to: string; reason: string }[];
    registered_at: string;
    updated_at: string;
    health: { status: string; detail: string; checked_at: string } | null;
  } | null;
}
