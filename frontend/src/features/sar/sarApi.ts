// Typed calls to the production SAR routes. Paths are relative to API_BASE (/api/v1).
// Writes go through apiRequest so the bearer token is added the same way on every screen.
import { apiRequest } from '../../api/client';
import type { SarDraft, SarExport, SarJob, SarVersion } from './types';

const json: HeadersInit = { 'Content-Type': 'application/json' };
const id = encodeURIComponent;

/** The ETag the server sends for a draft is the quoted version number. */
export function etagFor(draft: Pick<SarDraft, 'current_version_no'>): string {
  return `"${draft.current_version_no}"`;
}

export const sarApi = {
  startDrafting: (caseId: string, idempotencyKey: string) =>
    apiRequest<SarJob>(`/cases/${id(caseId)}/sar-drafts`, {
      method: 'POST',
      headers: { 'Idempotency-Key': idempotencyKey },
    }),
  job: (jobId: string) => apiRequest<SarJob>(`/sar-jobs/${id(jobId)}`),
  draft: (draftId: string) => apiRequest<SarDraft>(`/sar-drafts/${id(draftId)}`),
  versions: (draftId: string) => apiRequest<SarVersion[]>(`/sar-drafts/${id(draftId)}/versions`),
  edit: (draft: SarDraft, narrative: string) =>
    apiRequest<SarDraft>(`/sar-drafts/${id(draft.id)}/versions`, {
      method: 'POST',
      body: JSON.stringify({ narrative }),
      headers: { ...json, 'If-Match': etagFor(draft) },
    }),
  decide: (draftId: string, decision: 'approved' | 'rejected') =>
    apiRequest<SarDraft>(`/sar-drafts/${id(draftId)}/approvals`, {
      method: 'POST',
      body: JSON.stringify({ decision }),
      headers: json,
    }),
  recordFiling: (draftId: string) =>
    apiRequest<SarDraft>(`/sar-drafts/${id(draftId)}/filing-records`, { method: 'POST' }),
  exportJson: (draftId: string) => apiRequest<SarExport>(`/sar-drafts/${id(draftId)}/export?format=json`),
};
