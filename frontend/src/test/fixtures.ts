import type { AuditEvent, CaseRecord, Finding, KycList, KycRecord, ScreeningHit, Transaction } from '../api/types';

// Synthetic data only (CLAUDE.md, section 1). Names, IDs and amounts are invented.

export const findings: Finding[] = [
  {
    account_id: 'ACC-9042',
    typology: 'structuring',
    severity: 'high',
    txn_ids: ['T001', 'T002', 'T003'],
    summary: 'Three deposits just under the $10,000 threshold within 48 hours',
    first_timestamp: '2026-11-01T09:00:00',
    last_timestamp: '2026-11-02T17:30:00',
  },
  {
    account_id: 'ACC-1007',
    typology: 'rapid_movement',
    severity: 'medium',
    txn_ids: ['T010'],
    summary: 'Funds left the account within a day of arrival',
    first_timestamp: '2026-11-05T10:00:00',
    last_timestamp: '2026-11-05T10:00:00',
  },
];

export const screeningHits: ScreeningHit[] = [
  {
    account_id: 'ACC-9042',
    txn_id: 'T002',
    counterparty: 'Acme S*****',
    entity_name: 'Acme Shipping Ltd',
    score: 0.92,
    match_type: 'near',
    timestamp: '2026-11-02',
  },
];

export const transactions: Transaction[] = [
  { txn_id: 'T001', account_id: 'ACC-9042', date: '2026-11-01', counterparty: 'Cafe A***', amount_usd: 9500, memo: 'cash' },
  { txn_id: 'T002', account_id: 'ACC-9042', date: '2026-11-02', counterparty: 'Acme S*****', amount_usd: 9800 },
  { txn_id: 'T010', account_id: 'ACC-1007', date: '2026-11-05', counterparty: 'Trade B***', amount_usd: 42000 },
];

export function caseRecord(overrides: Partial<CaseRecord> = {}): CaseRecord {
  return {
    case_id: 'CASE-1',
    account_id: 'ACC-9042',
    filed: false,
    filed_by: null,
    elapsed_s: 12.4,
    payload: {
      status: 'pending_officer_approval',
      narrative: {
        who: 'Account ACC-9042 holder (masked).',
        what: 'Three cash deposits below the reporting threshold (T001, T002, T003).',
        when: 'Between 2026-11-01 and 2026-11-02.',
        where: 'Retail account, ledger synthetic.',
        why: 'Pattern consistent with structuring.',
      },
      cited_txn_ids: ['T001', 'T002'],
      labels: ['AI-generated', 'Requires officer review'],
      provider: 'claude',
      drafted_by: 'analyst-1',
      approved_by: null,
      ai_generated: true,
      requires_compliance_hitl: true,
    },
    ...overrides,
  };
}

export const auditEvents: AuditEvent[] = [
  { timestamp: '2026-11-03T10:00:00Z', action: 'sar.draft', actor_id: 'analyst-1', status: 'ok' },
];

export const kycList: KycList = {
  items: [
    {
      id: 'KYC-1',
      created: '2026-12-01T09:00:00Z',
      customer: 'Ana P*****',
      alert: true,
      attributes: { name: 'alert', address: 'clear' },
      decision: 'pending',
    },
  ],
  total: 1,
  pending_review: 1,
};

export const kycRecord: KycRecord = {
  id: 'KYC-1',
  owner: 'analyst-1',
  created: '2026-12-01T09:00:00Z',
  customer: {
    full_name: 'Ana P*****',
    mobile: '+44 ******1234',
    address: '12 Example Road',
    country: 'GB',
    document_type: 'passport',
    issuing_country: 'GB',
    document_expiry: '2030-01-01',
    kyc_status: 'pending',
    id_verification: 'not_checked',
  },
  result: {
    alert: true,
    attributes: [
      { attribute: 'name', status: 'alert' },
      { attribute: 'address', status: 'clear' },
    ],
  },
  photo_stored: false,
  decision: null,
};
