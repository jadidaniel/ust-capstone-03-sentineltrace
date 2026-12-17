import { screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { renderApp } from '../test/renderApp';
import { stubSession } from '../test/mockApi';

// Expected navigation per role, from TECH_SPEC 8.1 and PRD section 3.
const EXPECTED: Array<[string[], string[]]> = [
  [['Analyst'], ['Alerts', 'SAR drafts', 'Screening', 'KYC']],
  [['Senior Investigator'], ['Alerts', 'SAR drafts', 'Screening', 'KYC']],
  [['Compliance Officer'], ['Alerts', 'SAR drafts', 'Screening', 'KYC']],
  [['Admin'], ['Admin']],
  [['Auditor'], ['Audit']],
  [['Platform Operator'], ['Platform']],
  [['Unknown group'], []],
];

describe('side navigation shows only the items the role may see', () => {
  it.each(EXPECTED)('roles %j see %j', async (roles, expectedLinks) => {
    stubSession({ kind: 'signedIn', roles });
    renderApp('/alerts');

    const nav = await screen.findByRole('navigation', { name: 'Main' });
    if (expectedLinks.length === 0) {
      expect(within(nav).queryAllByRole('link')).toHaveLength(0);
      expect(within(nav).getByText(/No screens are available/)).toBeInTheDocument();
      return;
    }
    const links = within(nav)
      .getAllByRole('link')
      .map((link) => link.textContent);
    expect(links).toEqual(expectedLinks);
  });

  it('shows the signed-in roles in the header', async () => {
    stubSession({ kind: 'signedIn', roles: ['Compliance Officer'] });
    renderApp('/alerts');

    expect(await screen.findByText(/Signed in as: Test User \(Compliance Officer\)/)).toBeInTheDocument();
  });
});
