import { ANALYST_PLUS, type Role } from '../auth/roles';

// Screen table from TECH_SPEC 8.1. "all" means no role check (sign-in page).
export interface ScreenSpec {
  title: string;
  allowedRoles: readonly Role[] | 'all';
  /** Label in the side navigation. Omitted for screens reached from another screen. */
  navLabel?: string;
}

export const SCREENS = {
  login: { title: 'Sign in', allowedRoles: 'all' },
  alerts: { title: 'Alerts', allowedRoles: ANALYST_PLUS, navLabel: 'Alerts' },
  cases: { title: 'SAR drafts', allowedRoles: ANALYST_PLUS, navLabel: 'SAR drafts' },
  case: { title: 'Case workspace', allowedRoles: ANALYST_PLUS },
  sarDraft: { title: 'SAR editor', allowedRoles: ANALYST_PLUS },
  screening: { title: 'Screening', allowedRoles: ANALYST_PLUS, navLabel: 'Screening' },
  kyc: { title: 'KYC', allowedRoles: ANALYST_PLUS, navLabel: 'KYC' },
  kycNew: { title: 'New customer screening', allowedRoles: ANALYST_PLUS },
  kycCase: { title: 'KYC case', allowedRoles: ANALYST_PLUS },
  audit: { title: 'Audit', allowedRoles: ['Auditor'], navLabel: 'Audit' },
  admin: { title: 'Admin', allowedRoles: ['Admin'], navLabel: 'Admin' },
  platform: { title: 'Platform', allowedRoles: ['Platform Operator'], navLabel: 'Platform' },
} as const satisfies Record<string, ScreenSpec>;
