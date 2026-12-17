// Roles from PRD_v2 section 3 (IdP groups mapped by configuration).
export const ROLES = [
  'Analyst',
  'Senior Investigator',
  'Compliance Officer',
  'Admin',
  'Auditor',
  'Platform Operator',
] as const;

export type Role = (typeof ROLES)[number];

// "Analyst+" in TECH_SPEC 8.1: any investigator-side role.
export const ANALYST_PLUS: readonly Role[] = ['Analyst', 'Senior Investigator', 'Compliance Officer'];

// Officer-only actions (approve, reject, file, edit, erase, KYC decisions). The
// server re-checks every one; this only decides which controls are shown.
export function isOfficer(userRoles: readonly string[]): boolean {
  return userRoles.includes('Compliance Officer');
}

// Deny by default: a role the client does not know grants nothing.
export function hasAnyRole(userRoles: readonly string[], allowed: readonly string[]): boolean {
  return userRoles.some((role) => allowed.includes(role));
}
