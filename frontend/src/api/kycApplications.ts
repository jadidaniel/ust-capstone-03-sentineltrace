// Typed calls for customer onboarding screening. They use the API the demo sign-in talks to
// (`/onboarding/meta` and `/onboarding/screen`, app/api.py). There is no field for a government ID
// number, here or in the API (ADR-006). The photo is sent once for screening.
import { apiRequest } from './client';
import type { KycList } from './types';

export interface DocRule {
  expiry: string; // none | required_future | recent_3m | optional
  issuing_country: string; // a fixed country code | required | optional
}

export interface KycMeta {
  countries: { code: string; name: string }[];
  document_types: string[];
  doc_rules: Record<string, DocRule>;
  id_verification: string[];
  kyc_statuses: string[];
}

export interface KycMatch {
  entity_id?: string;
  name?: string;
  score?: number;
  match_type?: string;
  signals?: string[];
  [key: string]: unknown;
}

export interface KycAttribute {
  attribute: string;
  triggers_alert: boolean;
  status: string;
  matches: KycMatch[];
  note: string;
}

export interface KycScreenResult {
  id: string;
  customer: { full_name: string; mobile: string; document_type: string; id_verification: string };
  result: { alert: boolean; attributes: KycAttribute[]; notes: string[] };
  photo_stored: boolean;
  decision: unknown;
}

/** The form fields the server takes. Each one is sent as a multipart form field. */
export type KycFields = Record<
  | 'full_name'
  | 'mobile'
  | 'address'
  | 'country'
  | 'document_type'
  | 'issuing_country'
  | 'document_expiry'
  | 'kyc_status'
  | 'id_verification',
  string
>;

export interface KycListFilters {
  alert?: boolean;
  decision?: 'pending' | 'clear' | 'escalate';
}

export const kycApplications = {
  /** Screening history, newest first. GET /onboarding?alert=&decision= */
  list: (filters: KycListFilters = {}) => {
    const params = new URLSearchParams();
    if (filters.alert !== undefined) params.set('alert', String(filters.alert));
    if (filters.decision) params.set('decision', filters.decision);
    const query = params.toString();
    return apiRequest<KycList>(`/onboarding${query ? `?${query}` : ''}`);
  },
  meta: () => apiRequest<KycMeta>('/onboarding/meta'),
  screen: (fields: KycFields, photo: File | null) => {
    const body = new FormData();
    for (const [name, value] of Object.entries(fields)) body.append(name, value);
    if (photo !== null) body.append('photo', photo, photo.name);
    return apiRequest<KycScreenResult>('/onboarding/screen', { method: 'POST', body });
  },
};
