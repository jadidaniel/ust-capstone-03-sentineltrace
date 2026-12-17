import { describe, expect, it } from 'vitest';
import { findings, transactions } from '../test/fixtures';
import { distinct, filterFindings, NO_FILTER, sortFindings, transactionsFor } from './findings';

describe('findings filters and order', () => {
  it('returns every finding when no filter is set', () => {
    expect(filterFindings(findings, NO_FILTER)).toHaveLength(findings.length);
  });

  it('combines account, typology and severity filters with AND', () => {
    const shown = filterFindings(findings, {
      accounts: ['ACC-9042'],
      typologies: ['structuring'],
      severities: ['high'],
    });
    expect(shown.map((f) => f.account_id)).toEqual(['ACC-9042']);

    const none = filterFindings(findings, { accounts: ['ACC-9042'], typologies: ['rapid_movement'], severities: [] });
    expect(none).toEqual([]);
  });

  it('sorts high severity first, then by account', () => {
    const sorted = sortFindings([findings[1], findings[0]]);
    expect(sorted.map((f) => f.severity)).toEqual(['high', 'medium']);
  });

  it('lists distinct values in order', () => {
    expect(distinct(['b', 'a', 'b'])).toEqual(['a', 'b']);
  });
});

describe('transactions for a selection', () => {
  it('shows every transaction when no account is selected', () => {
    expect(transactionsFor(transactions, [])).toHaveLength(transactions.length);
  });

  it('shows only the selected accounts', () => {
    const picked = transactionsFor(transactions, ['ACC-1007']);
    expect(picked.map((t) => t.txn_id)).toEqual(['T010']);
  });
});
