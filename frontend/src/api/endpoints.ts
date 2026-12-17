// Typed wrappers over apiRequest, one per API route the screens use. Paths are
// relative to API_BASE (/api/v1). Writes are sent through apiRequest so the
// CSRF header is added the same way on every screen.
import { apiRequest } from './client';
import type {
  AuditEvent,
  CaseRecord,
  Finding,
  KycList,
  KycRecord,
  ScreeningHit,
  Transaction,
} from './types';

export const api = {
  findings: () => apiRequest<Finding[]>('/findings'),
  screening: () => apiRequest<ScreeningHit[]>('/screening'),
  transactions: () => apiRequest<Transaction[]>('/transactions'),

  cases: () => apiRequest<CaseRecord[]>('/cases'),
  createCase: (accountId: string) =>
    apiRequest<CaseRecord>('/cases', { method: 'POST', body: JSON.stringify({ account_id: accountId }), headers: jsonHeaders() }),
  editCase: (caseId: string, narrative: string) =>
    apiRequest<CaseRecord>(`/cases/${encodeURIComponent(caseId)}/edit`, {
      method: 'POST',
      body: JSON.stringify({ narrative }),
      headers: jsonHeaders(),
    }),
  approveCase: (caseId: string) => apiRequest<CaseRecord>(`/cases/${encodeURIComponent(caseId)}/approve`, { method: 'POST' }),
  rejectCase: (caseId: string) => apiRequest<CaseRecord>(`/cases/${encodeURIComponent(caseId)}/reject`, { method: 'POST' }),
  fileCase: (caseId: string) => apiRequest<CaseRecord>(`/cases/${encodeURIComponent(caseId)}/file`, { method: 'POST' }),
  eraseCase: (caseId: string) => apiRequest<unknown>(`/cases/${encodeURIComponent(caseId)}`, { method: 'DELETE' }),
  exportCase: (caseId: string) =>
    apiRequest<{ text: string }>(`/cases/${encodeURIComponent(caseId)}/export`).then((body) => body.text),
  caseAudit: (caseId: string) => apiRequest<AuditEvent[]>(`/cases/${encodeURIComponent(caseId)}/audit`),

  kycList: (filter: { alert?: boolean; decision?: string } = {}) => {
    const params = new URLSearchParams();
    if (filter.alert !== undefined) params.set('alert', String(filter.alert));
    if (filter.decision) params.set('decision', filter.decision);
    const query = params.toString();
    return apiRequest<KycList>(`/onboarding${query ? `?${query}` : ''}`);
  },
  kycRecord: (kycId: string) => apiRequest<KycRecord>(`/onboarding/${encodeURIComponent(kycId)}`),
  kycDecide: (kycId: string, decision: 'clear' | 'escalate', reason: string) =>
    apiRequest<KycRecord>(`/onboarding/${encodeURIComponent(kycId)}/decision`, {
      method: 'POST',
      body: JSON.stringify({ decision, reason }),
      headers: jsonHeaders(),
    }),
};

function jsonHeaders(): HeadersInit {
  return { 'Content-Type': 'application/json' };
}
