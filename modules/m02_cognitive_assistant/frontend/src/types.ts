// Types mirroring contract assistant.portal-status@1.0.0 (owned by M02).

export type FeatureKey =
  | "new_conversation" | "conversation_history" | "query" | "attach_pdf" | "my_documents" | "document_library"
  | "document_viewer" | "processing_progress" | "search" | "compare_documents" | "research" | "references" | "my_reports";
export type FeatureStatus = "AVAILABLE" | "NOT_AVAILABLE" | "UNKNOWN";
export type Reason = "service_pending" | "security_restricted" | "integration_pending" | "platform_unreachable" | null;

export interface Feature {
  key: FeatureKey;
  status: FeatureStatus;
  available: boolean;
  reason: Reason;
}

export interface PortalStatus {
  platform: { name: string; acronym: string };
  generated_at: string;
  correlation_id: string;
  availability_checked: boolean;
  features: Feature[];
  summary: { available: number; total: 13 };
  security: { uploads_allowed: boolean; agent_execution_allowed: boolean };
}
