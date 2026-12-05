// Types mirroring contract dashboard.overview@2.0.0 and dashboard.event@1.0.0 (owned by M01).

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

// ---------------------------------------------------------------- administration (CR-0007, phase H)
export interface AdminUser { user_id?: string; username: string; display_name: string | null; role: string; expires_at?: string | null }
export interface IamUser {
  id: string; username: string; display_name: string; role: "ADMINISTRADOR" | "USUARIO"; active: boolean;
  locked: boolean; created_at?: string; last_login_at?: string | null;
}
export interface AuditEvent {
  seq: number; ts: string; actor: string; action: string; target: string; outcome: string; source_module: string;
  correlation_id: string; detail: Record<string, unknown>;
}
export interface SourceStats { status: "ok" | "unavailable" | "not_configured"; data: Record<string, any> | null; latency_ms?: number; error?: string }
export interface ProcessStats {
  status: "ok" | "unavailable"; readiness?: string | null; readiness_ms?: number; rss_bytes?: number | null;
  uptime_s?: number | null; http_requests_total?: number | null; error?: string;
}
export interface HostStats {
  load: { "1m": number; "5m": number; "15m": number } | null; cpus: number | null; cpu_percent: number | null;
  memory: { total_bytes: number; available_bytes: number; used_percent: number } | null; uptime_s: number | null;
  disk: { total_bytes: number; free_bytes: number; used_percent: number | null } | null;
}
export interface PlatformMetrics {
  generated_at: string; stats: Record<string, SourceStats>; processes: Record<string, ProcessStats>; host: HostStats;
  self: { memory_bytes: number; memory_limit_bytes: number | null; cpu_percent: number | null; pids: number | null } | null;
}
export interface AdminSettings {
  version: string; environment: string; refresh: { min_s: number; max_s: number; default_s: number };
  metrics_poll_interval_s: number; core_poll_interval_s: number; sources: Record<string, boolean>;
  assistant_portal_url: string | null; cookie_secure: boolean;
}
