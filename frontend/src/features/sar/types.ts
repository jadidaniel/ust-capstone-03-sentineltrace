// Response shapes of the production SAR API (backend/app/modules/sar/schemas/views.py).
// Text is rendered as React children, never as HTML.
import type { DraftGuidance } from '../guidance/types';

export type JobStatus = 'queued' | 'running' | 'succeeded' | 'failed';
export type DraftStatus = 'pending_officer_approval' | 'approved' | 'rejected' | 'filed';

export interface JobFailure {
  code: string;
  message: string;
  missing_sections: string[];
  control_id: string | null;
  /** Model text that passed the output guardrails but lacks sections. Read-only, never a draft. */
  partial_text: string | null;
}

export interface SarJob {
  id: string;
  case_id: string;
  status: JobStatus;
  progress: number;
  attempts: number;
  draft_id: string | null;
  failure: JobFailure | null;
  created_at: string;
  updated_at: string;
}

export interface SarVersion {
  id: string;
  version_no: number;
  author_id: string;
  content_hash: string;
  narrative: string;
  diff: string;
  created_at: string;
}

export interface SarDecision {
  decision: string;
  approver_id: string;
  sar_version_id: string;
  decided_at: string;
}

export interface SarFiling {
  id: string;
  recorded_by_id: string;
  approver_id: string;
  version_hash: string;
  recorded_at: string;
  transmitted: false;
}

export interface SarDraft {
  id: string;
  case_id: string;
  status: DraftStatus;
  requires_compliance_hitl: true;
  ai_generated: true;
  ai_label: string;
  prompt_id: string;
  prompt_version: string;
  provider: string;
  provider_label: string;
  model_id: string;
  current_version_no: number;
  current_version_hash: string;
  sections: Record<string, string>;
  narrative: string;
  cited_txn_ids: string[];
  decision: SarDecision | null;
  filing: SarFiling | null;
  legal_hold: boolean;
  retain_until: string;
  created_at: string;
  /** Passages the model was shown (FR-RAG-07). Absent on drafts from before guidance existed. */
  guidance?: DraftGuidance;
}

/** The export contract (FR-SAR-06): narrative plus the AI label and provenance. */
export interface SarExport {
  ai_label: string;
  prompt_version: string;
  provider: string;
  model_id: string;
  requires_compliance_hitl: true;
  narrative: Record<string, string>;
}
