// Types of the data the portal receives from its own backend (same origin). No module identifiers appear here.

// ---- contract assistant.portal-status@1.0.0 (public availability)
export type FeatureKey =
  | "new_conversation" | "conversation_history" | "query" | "attach_pdf" | "my_documents" | "document_library"
  | "document_viewer" | "processing_progress" | "search" | "compare_documents" | "research" | "references" | "my_reports";
export type FeatureStatus = "AVAILABLE" | "NOT_AVAILABLE" | "UNKNOWN";
export type Reason = "service_pending" | "security_restricted" | "integration_pending" | "platform_unreachable" | null;
export interface Feature { key: FeatureKey; status: FeatureStatus; available: boolean; reason: Reason }
export interface PortalStatus {
  platform: { name: string; acronym: string };
  generated_at: string;
  correlation_id: string;
  availability_checked: boolean;
  features: Feature[];
  summary: { available: number; total: 13 };
  security: { uploads_allowed: boolean; agent_execution_allowed: boolean };
}

// ---- session
export interface User { username: string; display_name: string | null; role: string }
export interface Session { user: User; expires_at: string | null }

// ---- documents and versions
export interface Version {
  version: number; sha256: string; size_bytes: number; media_type: string; original_filename: string; page_count: number | null;
  pdf_version: string | null; encrypted: boolean; created_at: string; created_by: string; parent_version: number | null;
  change_description: string; validation: Record<string, unknown> | null; integrity?: string; active_content?: boolean;
}
export interface Doc {
  id: string; title: string; state: string; current_version: number; classification: string; tags: string[];
  created_at: string; updated_at: string; current: Version | null;
}
export interface DocPage { items: Doc[]; next_cursor: string | null }
export interface Stage { status: string; progress: number; stage?: string | null; done?: number | null; total?: number | null; active_version?: number | null }
export interface Processing {
  document_id: string; version: number; status: "ready" | "processing" | "indexing" | "error" | "cancelled";
  stages: { extraction?: Stage; index?: Stage }; searchable_version: number | null;
}

// ---- files, resumable uploads and structured data (CR-0009)
export interface FileFormat { format: string; media_type: string; label: string }
export interface FilesConfig { max_document_bytes: number | null; formats: FileFormat[]; ingestion_allowed: boolean }
export interface UploadSession {
  id: string; size_bytes: number; received_bytes: number; chunk_bytes: number; state: string; result_document_id: string | null;
}
export interface Column { index: number; letter: string; name: string; type: "text" | "number" | "date"; count: number; min: string | null; max: string | null; sum: string | null }
export interface Dataset { idx: number; name: string; sheet: string | null; kind: string; columns: Column[]; row_count: number; first_row: number; last_row: number }
export interface DatasetRows { columns: { letter: string; name: string }[]; rows: { row: number; cells: string[] }[]; first_row: number; last_row: number }

// ---- assistant
/** Position inside a non-PDF document (sheet and range, slide, paragraphs, lines or path). */
export interface Locator {
  kind: "sheet" | "records" | "slide" | "paragraphs" | "lines" | "path"; sheet?: string | null; range?: string; cells?: string[];
  slide?: number; section?: string; paragraph_start?: number; paragraph_end?: number; line_start?: number; line_end?: number;
  path?: string; path_end?: string;
}
export interface Citation {
  n: number; document_id: string; title: string; version: number; page: number; bbox?: number[] | null;
  excerpt?: string; href?: string; locator?: Locator;
}
export interface Message {
  id: string; role: "user" | "assistant"; task: string; content: string; citations: Citation[]; grounded?: boolean;
  status: string; model?: string | null; created_at: string; document_ids?: string[];
}
export interface Conversation { id: string; title: string; created_at: string; updated_at: string; messages?: Message[] }
export interface Processed { page_count: number }
export interface Source { n: number; document_id: string; title: string; version: number; page: number; excerpt: string; suspicious?: boolean; locator?: Locator }
export type StreamEvent =
  | { type: "accepted"; message_id?: string }
  | { type: "status"; stage: string }
  | { type: "sources"; sources: Source[] }
  | { type: "token"; text: string }
  | { type: "done"; message: Message }
  | { type: "error"; message: string };
export interface ModelInfo { name: string; label: string; available: boolean }
export interface Models { default: string; items: ModelInfo[] }
export type Task = "answer" | "summary" | "extract" | "compare" | "report";

export interface DiffChange { kind: "added" | "removed" | "changed"; page_a: number | null; page_b: number | null; text_a: string; text_b: string }
export interface DiffResult {
  a: { document_id: string; version: number; title: string; lines: number };
  b: { document_id: string; version: number; title: string; lines: number };
  similarity: number; identical: boolean; summary: { added: number; removed: number; changed: number };
  changes: DiffChange[]; truncated: boolean;
}
export interface Rewrite { status: string; suggestion: string | null; message?: string }

// ---- editor
export type EditOp = "rotate" | "delete" | "reorder" | "insert_blank" | "merge" | "split" | "add_text" | "add_image" |
  "highlight" | "note" | "freetext" | "replace_text";
export interface Analysis {
  editable: boolean; operations: EditOp[]; warnings: string[]; reason: string | null; pages: number;
  signed?: boolean; encrypted?: boolean; form_fields?: number; pdfa?: string | null; fonts?: number;
}
export interface Check { name: string; ok: boolean; detail: string; severity: "info" | "warning" | "error" }
export interface ValidationReport {
  passed: boolean; checked_at: string; checks: Check[]; errors: number; warnings: number; pages_before: number;
  pages_after: number; deleted_pages: number[]; new_pages: number[]; operations: string[];
  visual: { pages_compared: number; sampled?: boolean; outside_changes?: number }; duration_ms: number;
}
export interface PageRef { origin: number | null; rotation: number; zones: number[][]; source: string }
export interface EditorSession {
  id: string; document_id: string; version: number; title: string; pages: number; page_map: PageRef[];
  analysis: Analysis; history: string[]; can_undo: boolean; modified: boolean; validation: ValidationReport | null;
}
