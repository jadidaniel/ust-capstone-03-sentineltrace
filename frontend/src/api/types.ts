// Response shapes for the SentinelTrace API (app/api.py). Hand-written; the
// typed client will be generated from OpenAPI later (TECH_SPEC 3). Every value
// is masked or synthetic. Text is rendered as React children, never as HTML.

export type Severity = 'high' | 'medium' | 'low';

export interface Finding {
  account_id: string;
  typology: string;
  severity: Severity | string;
  txn_ids: string[];
  summary: string;
  first_timestamp: string;
  last_timestamp: string;
}

export interface ScreeningHit {
  account_id: string;
  txn_id: string;
  counterparty: string;
  entity_name: string;
  score: number;
  match_type: 'exact' | 'near' | string;
  timestamp: string;
}

export interface Transaction {
  txn_id: string;
  account_id: string;
  date: string;
  counterparty: string;
  amount_usd: number;
  memo?: string;
}

export interface Narrative {
  who: string;
  what: string;
  when: string;
  where: string;
  why: string;
}

export type CaseStatus = 'pending_officer_approval' | 'approved' | 'rejected';

export interface CasePayload {
  status: CaseStatus | string;
  narrative: Narrative;
  cited_txn_ids: string[];
  labels: string[];
  provider: string;
  drafted_by: string;
  approved_by?: string | null;
  ai_generated: boolean;
  requires_compliance_hitl: boolean;
}

export interface CaseRecord {
  case_id: string;
  account_id: string;
  filed: boolean;
  filed_by?: string | null;
  elapsed_s: number;
  payload: CasePayload;
}

export interface AuditEvent {
  timestamp: string;
  action: string;
  actor_id: string;
  status: string;
}

export type KycAttributeStatus = string;

export interface KycSummary {
  id: string;
  created: string;
  customer: string;
  alert: boolean;
  attributes: Record<string, KycAttributeStatus>;
  decision: 'pending' | 'clear' | 'escalate' | string;
}

export interface KycDecision {
  decision: 'clear' | 'escalate';
  by: string;
  reason?: string | null;
}

export interface KycRecord {
  id: string;
  owner: string;
  created: string;
  customer: {
    full_name: string;
    mobile: string;
    address: string;
    country: string;
    document_type: string;
    issuing_country: string;
    document_expiry: string;
    kyc_status: string;
    id_verification: string;
  };
  result: {
    alert: boolean;
    attributes: Array<{ attribute: string; status: string }>;
  };
  photo_stored: boolean;
  decision: KycDecision | null;
}

export interface KycList {
  items: KycSummary[];
  total: number;
  pending_review: number;
}
