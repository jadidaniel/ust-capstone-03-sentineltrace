// Typed calls for the production KYC onboarding API (backend/app/modules/kyc/api).
// There is no field for a government ID number, here or in the API (ADR-006). The photo, when one
// is chosen, is sent once for screening and is not stored by the server.
import { apiRequest } from './client';

export interface KycMeta {
  document_types: string[];
  kyc_statuses: string[];
  attestation_statuses: string[];
  products: string[];
  channels: string[];
  countries: { code: string; name: string }[];
  face_threshold_calibrated: boolean;
}

export interface KycApplicationCreate {
  full_name: string;
  aliases: string[];
  address: string;
  country: string;
  mobile: string;
  document_type: string;
  issuing_country: string;
  document_expiry: string;
  kyc_status: string;
  product: string;
  channel: string;
  pep_declared: boolean;
  photo_base64?: string;
}

export interface KycMatch {
  entity_id: string;
  list_name?: string;
  list_status?: string;
  score?: number;
  match_type?: string;
  queried_as?: string;
}

export interface KycAttribute {
  attribute: string;
  triggers_alert: boolean;
  status: string;
  matches: KycMatch[];
  note: string;
}

export interface KycFactor {
  factor: string;
  value: string;
  points: number;
  forces_high: boolean;
}

export interface KycApplicationResult {
  id: string;
  status: string;
  alert: boolean;
  alternate_identity: boolean;
  risk_rating: string | null;
  requires_human_decision: boolean;
  mobile_masked: string;
  screening: { attributes?: KycAttribute[]; notes?: string[] };
  rating: { rating: string; score: number; factors: KycFactor[] } | null;
}

export const kycApplications = {
  meta: () => apiRequest<KycMeta>('/kyc/meta'),
  create: (body: KycApplicationCreate) =>
    apiRequest<KycApplicationResult>('/kyc/applications', {
      method: 'POST',
      body: JSON.stringify(body),
      headers: { 'Content-Type': 'application/json' },
    }),
};
