// Retrieval-only guidance for a case. The route makes no model call.
import { apiRequest } from '../../api/client';
import type { GuidancePanelData } from './types';

export const guidanceApi = {
  forCase: (caseId: string) => apiRequest<GuidancePanelData>(`/cases/${encodeURIComponent(caseId)}/guidance`),
};
