import { screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { renderApp } from '../test/renderApp';
import { stubSession } from '../test/mockApi';

describe('screen placeholders (TECH_SPEC 8.1)', () => {
  it.each([
    ['/alerts', 'Alerts', ['Analyst']],
    ['/cases/CASE-1', 'Case workspace', ['Analyst']],
    ['/cases/CASE-1/sar/DRAFT-1', 'SAR editor', ['Analyst']],
    ['/screening', 'Screening', ['Analyst']],
    ['/kyc', 'KYC', ['Analyst']],
    ['/kyc/KYC-1', 'KYC case', ['Analyst']],
    ['/audit', 'Audit', ['Auditor']],
    ['/admin', 'Admin', ['Admin']],
    ['/platform', 'Platform', ['Platform Operator']],
  ])('%s renders its placeholder with the title and allowed roles', async (path, title, roles) => {
    stubSession({ kind: 'signedIn', roles });
    renderApp(path);

    expect(await screen.findByRole('heading', { level: 1, name: title })).toBeInTheDocument();
    expect(screen.getByText(/This screen is a placeholder/)).toBeInTheDocument();
    expect(screen.getByText(/Roles allowed:/)).toBeInTheDocument();
    expect(document.title).toBe(`${title} | SentinelTrace`);
  });

  it('renders the sign-in page at /login without calling the session route', async () => {
    const fetchMock = stubSession({ kind: 'signedIn', roles: ['Analyst'] });
    renderApp('/login');

    expect(await screen.findByRole('heading', { level: 1, name: 'Sign in to SentinelTrace' })).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(document.title).toBe('Sign in | SentinelTrace');
  });
});
