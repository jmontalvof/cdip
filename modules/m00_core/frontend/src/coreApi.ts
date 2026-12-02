// CDIP M00 Core — typed HTTP API view (read-only). Source of truth: the JSON Schema contracts
// served by GET /api/v1/contracts and the OpenAPI document of the Core.
// Not compiled in phase 0 (no Node.js toolchain on the host).

export type ModuleState =
  | "discovered" | "registered" | "starting" | "running"
  | "degraded" | "stopping" | "stopped" | "failed";

export type HealthStatus = "ok" | "degraded" | "down" | "unknown" | "inactive" | "not_deployed";

export interface ModuleSummary {
  id: string;
  slug: string;
  name: string;
  version: string;
  criticality: "critical" | "high" | "medium" | "low";
  state: ModuleState;
  source: "discovery" | "self-registration" | "bootstrap";
  service: string;
  capabilities: string[];
  issues: string[];
  registered_at: string;
  updated_at: string;
  health: { status: HealthStatus; detail: string; checked_at: string } | null;
}

export interface ModuleHealth {
  module_id: string;
  name: string;
  state: ModuleState;
  criticality: string;
  status: HealthStatus;
  detail: string;
  latency_ms: number;
  breaker: "closed" | "open" | "half_open";
  consecutive_failures: number;
  checked_at: string;
}

export interface AggregateHealth {
  status: "ok" | "degraded" | "down";
  checked_at: string;
  core: { module_id: "M00"; status: "ok" | "down"; state: string; checked_at: string };
  modules: ModuleHealth[];
  not_deployed: { module_id: string; name: string; catalog_status: string; status: "not_deployed" }[];
  summary: { registered: number; probed: number; not_deployed: number; by_status: Record<string, number> };
}

export interface SafetyStatus {
  mode: "fail_closed" | "enforced";
  agent_execution_allowed: boolean;
  default_policy_decision: "deny";
  retrieved_content_trust: "untrusted";
  critical_controls: "deterministic";
  providers: Record<string, { module_id: string; registered: boolean; state: string; available: boolean }>;
  contracts: string[];
}

export interface ContractSummary {
  name: string;
  version: string;
  owner: string;
  status: string;
  intended_provider: string | null;
  sha256: string;
  title: string | null;
  uri: string;
}

function newCorrelationId(): string {
  return `ui-${crypto.randomUUID()}`;
}

export class CoreApiClient {
  constructor(private readonly baseUrl: string) {}

  private async get<T>(path: string, correlationId = newCorrelationId()): Promise<T> {
    const res = await fetch(`${this.baseUrl}${path}`, { headers: { "X-Correlation-ID": correlationId } });
    if (!res.ok) throw new Error(`Core API ${path} failed: HTTP ${res.status}`);
    return (await res.json()) as T;
  }

  modules() { return this.get<{ modules: ModuleSummary[] }>("/api/v1/modules"); }
  aggregateHealth() { return this.get<AggregateHealth>("/api/v1/health/aggregate"); }
  safety() { return this.get<SafetyStatus>("/api/v1/integration/safety"); }
  contracts() { return this.get<{ contracts: ContractSummary[] }>("/api/v1/contracts"); }
}
