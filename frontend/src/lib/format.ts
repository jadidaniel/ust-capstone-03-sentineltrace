import type { CaseRecord, Narrative } from '../api/types';
import type { StatusTone } from '../theme/tokens';

// Labels and tones carried over from ui/theme.py so the React screens say the
// same things as the prototype.
export const SECTION_LABELS: Record<keyof Narrative, string> = {
  who: 'Who',
  what: 'What',
  when: 'When',
  where: 'Where',
  why: 'Why',
};

export const STATUS_LABEL: Record<string, string> = {
  pending_officer_approval: 'Awaiting officer review',
  approved: 'Approved',
  rejected: 'Rejected',
  filed: 'Filed',
};

export const STATUS_TONE: Record<string, StatusTone> = {
  pending_officer_approval: 'warn',
  approved: 'ok',
  rejected: 'danger',
  filed: 'info',
};

/** "high_severity" -> "High severity". Unknown input is only reshaped, never invented. */
export function nice(value: string): string {
  const spaced = value.replace(/_/g, ' ').trim();
  return spaced.charAt(0).toUpperCase() + spaced.slice(1);
}

/** The status a case shows: filed wins over the stored payload status. */
export function caseStatus(record: CaseRecord): string {
  return record.filed ? 'filed' : record.payload.status;
}

export function statusLabel(status: string): string {
  return STATUS_LABEL[status] ?? nice(status);
}

export function statusTone(status: string): StatusTone {
  return STATUS_TONE[status] ?? 'neutral';
}

/** The five-part narrative as plain lines, the same shape the officer edits. */
export function narrativeText(narrative: Narrative): string {
  return (Object.keys(SECTION_LABELS) as Array<keyof Narrative>)
    .map((key) => `${SECTION_LABELS[key]}: ${narrative[key] ?? ''}`)
    .join('\n');
}

/** US dollars with cents, for the ledger amounts shown on screen. */
export function formatUsd(amount: number): string {
  return new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' }).format(amount);
}
