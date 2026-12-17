import { describe, expect, it } from 'vitest';
import { caseStatus, formatUsd, narrativeText, nice, statusLabel, statusTone } from './format';
import { caseRecord } from '../test/fixtures';

describe('display text', () => {
  it('turns snake_case into a sentence-case label', () => {
    expect(nice('pending_officer_approval')).toBe('Pending officer approval');
    expect(nice('')).toBe('');
  });

  it('shows filed in place of the stored status', () => {
    expect(caseStatus(caseRecord())).toBe('pending_officer_approval');
    expect(caseStatus(caseRecord({ filed: true }))).toBe('filed');
  });

  it('gives every known status a label and a tone, and unknown ones a safe default', () => {
    expect(statusLabel('approved')).toBe('Approved');
    expect(statusTone('rejected')).toBe('danger');
    expect(statusLabel('new_state')).toBe('New state');
    expect(statusTone('new_state')).toBe('neutral');
  });

  it('writes the narrative in the same five-line shape the officer edits', () => {
    const text = narrativeText(caseRecord().payload.narrative);
    expect(text.split('\n').map((line) => line.split(':')[0])).toEqual(['Who', 'What', 'When', 'Where', 'Why']);
  });

  it('formats ledger amounts in US dollars', () => {
    expect(formatUsd(9800)).toBe('$9,800.00');
  });
});
