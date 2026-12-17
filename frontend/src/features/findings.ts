import type { Finding, ScreeningHit, Transaction } from '../api/types';

// Severity order for display: high first. Unknown values sort last.
const SEVERITY_RANK: Record<string, number> = { high: 0, medium: 1, low: 2 };

export function severityRank(severity: string): number {
  return SEVERITY_RANK[severity] ?? 3;
}

export interface FindingFilter {
  accounts: string[];
  typologies: string[];
  severities: string[];
}

export const NO_FILTER: FindingFilter = { accounts: [], typologies: [], severities: [] };

/** An empty list in a filter means "no restriction on this field". */
export function filterFindings(findings: Finding[], filter: FindingFilter): Finding[] {
  return findings.filter(
    (f) =>
      (filter.accounts.length === 0 || filter.accounts.includes(f.account_id)) &&
      (filter.typologies.length === 0 || filter.typologies.includes(f.typology)) &&
      (filter.severities.length === 0 || filter.severities.includes(f.severity)),
  );
}

export function sortFindings(findings: Finding[]): Finding[] {
  return [...findings].sort(
    (a, b) =>
      severityRank(a.severity) - severityRank(b.severity) ||
      a.account_id.localeCompare(b.account_id) ||
      a.typology.localeCompare(b.typology),
  );
}

export function distinct(values: string[]): string[] {
  return [...new Set(values)].sort();
}

/** Transactions for the selected accounts; with no selection, every transaction. */
export function transactionsFor(transactions: Transaction[], accounts: string[]): Transaction[] {
  return accounts.length === 0 ? transactions : transactions.filter((t) => accounts.includes(t.account_id));
}

/** Sanctions hits for one account, used beside a narrative. */
export function screeningFor(hits: ScreeningHit[], account: string): ScreeningHit[] {
  return hits.filter((h) => h.account_id === account);
}
