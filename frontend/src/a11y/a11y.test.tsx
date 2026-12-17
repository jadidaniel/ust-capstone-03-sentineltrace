import { screen } from '@testing-library/react';
import axe from 'axe-core';
import { describe, expect, it } from 'vitest';
import { renderApp } from '../test/renderApp';
import { stubSession } from '../test/mockApi';

// colour-contrast needs real layout and styles, which jsdom does not compute.
// Contrast is checked against the token pairs in src/theme/tokens.ts and in a
// browser-based check once Playwright is set up.
async function expectNoViolations() {
  const results = await axe.run(document.body, {
    rules: { 'color-contrast': { enabled: false } },
  });
  const summary = results.violations.map((v) => `${v.id}: ${v.help}`);
  expect(summary).toEqual([]);
}

describe('accessibility (axe-core, zero violations)', () => {
  it('login page has no axe violations', async () => {
    document.documentElement.lang = 'en';
    renderApp('/login');
    await screen.findByRole('heading', { level: 1, name: 'Sign in to SentinelTrace' });

    await expectNoViolations();
  });

  it('application shell has no axe violations', async () => {
    document.documentElement.lang = 'en';
    stubSession({ kind: 'signedIn', roles: ['Analyst'] });
    renderApp('/alerts');
    await screen.findByRole('heading', { level: 1, name: 'Alerts' });

    await expectNoViolations();
  });
});
