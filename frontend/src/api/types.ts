export type Role = "admin" | "reviewer" | "uploader";
export type DocumentStatus = "queued" | "processing" | "needs_review" | "approved" | "rejected" | "failed";
export type DocumentType = "invoice" | "receipt" | "contract" | "report" | "other";
export type FieldStatus = "missing" | "uncertain" | "extracted" | "corrected" | "validated";
export type Severity = "error" | "warning" | "info";
export type AnomalyLevel = "low" | "medium" | "high";

export interface User {
  id: string;
  email: string;
  full_name: string;
  role: Role;
  is_active: boolean;
  org_id: string;
}

export interface DocumentSummary {
  id: string;
  original_filename: string;
  status: DocumentStatus;
  document_type: DocumentType | null;
  size_bytes: number;
  page_count: number | null;
  review_reasons: string[];
  failure_reason: string | null;
  created_at: string;
  updated_at: string;
  version: number;
  /** Key values from the current extraction (absent until a document has been analysed). */
  supplier_name?: string | null;
  total_amount?: string | null;
  currency?: string | null;
  document_date?: string | null;
}

export type DocumentSort = "newest" | "oldest" | "name" | "status" | "amount_desc" | "amount_asc";

export interface DocumentPage {
  items: DocumentSummary[];
  total: number;
  page: number;
  page_size: number;
}

export interface Classification {
  id: string;
  document_type: DocumentType;
  confidence: number;
  rationale: string;
  source: "ai" | "human" | "system";
  is_current: boolean;
  created_at: string;
}

export interface Field {
  name: string;
  label: string;
  value: string | null;
  raw_value: string | null;
  confidence: number | null;
  status: FieldStatus;
  note: string | null;
}

export interface Extraction {
  id: string;
  version: number;
  source: "ai" | "human" | "system";
  model: string | null;
  input_tokens: number | null;
  output_tokens: number | null;
  llm_notes: string | null;
  created_at: string;
  fields: Field[];
}

export interface ValidationResult {
  id: string;
  rule_code: string;
  severity: Severity;
  field: string | null;
  message: string;
}

export interface Anomaly {
  id: string;
  kind: string;
  level: AnomalyLevel;
  explanation: string;
  details: Record<string, unknown>;
}

export interface Signal {
  code: string;
  strength: "strong" | "medium";
  weight: number;
  description: string;
}

export interface Duplicate {
  id: string;
  document_id: string;
  candidate_document_id: string;
  candidate_filename: string | null;
  document_filename?: string | null;
  score: number;
  signals: Signal[];
  reason: string;
  status: "open" | "confirmed" | "dismissed";
  created_at: string;
}

export interface Review {
  id: string;
  decision: "approved" | "rejected" | "corrected";
  comment: string;
  corrections: Record<string, unknown>;
  acknowledged_issues: boolean;
  reviewer_email: string | null;
  created_at: string;
}

export interface Job {
  id: string;
  status: "queued" | "running" | "succeeded" | "failed";
  attempts: number;
  max_attempts: number;
  last_error: string | null;
  run_after: string;
  created_at: string;
}

export interface DocumentDetail extends DocumentSummary {
  sha256: string;
  is_scanned: boolean;
  text_chars: number | null;
  uploaded_by_email: string | null;
  classification: Classification | null;
  classification_history: Classification[];
  extraction: Extraction | null;
  extraction_versions: number;
  validation_results: ValidationResult[];
  anomalies: Anomaly[];
  duplicates: Duplicate[];
  reviews: Review[];
  jobs: Job[];
  blocking_issues: string[];
  expected_fields: string[];
}

export interface AuditEvent {
  id: string;
  action: string;
  entity_type: string;
  entity_id: string | null;
  actor_type: "ai" | "human" | "system";
  actor_email: string | null;
  details: Record<string, unknown>;
  correlation_id: string | null;
  created_at: string;
}

export interface Stats {
  total_documents: number;
  by_status: Record<DocumentStatus, number>;
  by_type: Record<string, number>;
  needs_review: number;
  failed: number;
  validation_errors: number;
  validation_warnings: number;
  open_anomalies_by_level: Record<AnomalyLevel, number>;
  open_duplicates: number;
  uploads_last_14_days: { date: string; count: number }[];
  tokens_used: { input: number; output: number };
  decisions_last_14_days: { date: string; approved: number; rejected: number }[];
  /** Sum of extracted totals per currency; `total` is a decimal string. */
  value_by_currency: { status: "needs_review" | "approved"; currency: string; count: number; total: string }[];
}

export interface QueueItem extends DocumentSummary {
  error_count: number;
  warning_count: number;
  anomaly_count: number;
  duplicate_count: number;
  priority: number;
}

export interface AnomalyListItem {
  id: string;
  document_id: string;
  document_filename: string;
  kind: string;
  level: AnomalyLevel;
  explanation: string;
  created_at: string;
}

export interface DocTypeSpec {
  type: DocumentType;
  fields: string[];
  mandatory: string[];
}

export interface FieldSpec {
  name: string;
  label: string;
  kind: string;
  description: string;
}

export interface ReviewRequest {
  action: "approve" | "reject" | "save";
  expected_version: number;
  comment?: string;
  corrections?: Record<string, string | null>;
  document_type?: DocumentType;
  acknowledge_issues?: boolean;
}
