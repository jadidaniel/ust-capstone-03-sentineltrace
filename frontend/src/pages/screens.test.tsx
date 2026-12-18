import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { renderApp } from '../test/renderApp';
import { stubApi } from '../test/mockApi';
import { auditEvents, caseRecord, findings, kycList, kycRecord, screeningHits, transactions } from '../test/fixtures';

const shared = {
  'GET /findings': findings,
  'GET /screening': screeningHits,
  'GET /transactions': transactions,
};

describe('Alerts screen', () => {
  it('drafts a SAR for the one selected account and opens the new case', async () => {
    const { calls } = stubApi(['Analyst'], {
      ...shared,
      'POST /cases': [201, caseRecord({ case_id: 'CASE-NEW', account_id: 'ACC-9042' })],
      'GET /cases': [],
    });
    const { router } = renderApp('/alerts');

    const button = await screen.findByRole('button', { name: 'Investigate and draft SAR' });
    expect(button).toBeDisabled();

    fireEvent.click(await screen.findByRole('checkbox', { name: 'Select account ACC-9042' }));
    expect(button).toBeEnabled();
    fireEvent.click(button);

    await waitFor(() => expect(router.state.location.pathname).toBe('/cases/CASE-NEW'));
    const post = calls.find((c) => c.method === 'POST' && c.path === '/cases');
    expect(post?.body).toEqual({ account_id: 'ACC-9042' });
  });

  it('shows only the transactions of the selected account', async () => {
    stubApi(['Analyst'], shared);
    renderApp('/alerts');

    const table = await screen.findByRole('table', { name: 'Masked transactions' });
    await waitFor(() => expect(within(table).getAllByRole('row')).toHaveLength(transactions.length + 1));

    fireEvent.click(await screen.findByRole('checkbox', { name: 'Select account ACC-1007' }));
    expect(within(table).getAllByRole('row')).toHaveLength(2);
  });
});

describe('Screening screen', () => {
  it('lists sanctions and PEP hits with the match score as a percentage', async () => {
    stubApi(['Analyst'], shared);
    renderApp('/screening');

    expect(await screen.findByRole('table', { name: 'Sanctions and PEP hits' })).toBeInTheDocument();
    expect(screen.getByText('Acme Shipping Ltd')).toBeInTheDocument();
    expect(screen.getByText('92%')).toBeInTheDocument();
  });
});

describe('SAR drafts list', () => {
  it('shows the status word and an open button for each case', async () => {
    stubApi(['Analyst'], { 'GET /cases': [caseRecord()] });
    renderApp('/cases');

    expect(await screen.findByText('Awaiting officer review')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Open case CASE-1' })).toBeInTheDocument();
  });
});

describe('Case workspace', () => {
  const workspace = {
    'GET /cases': [caseRecord()],
    ...shared,
    'GET /cases/CASE-1/audit': auditEvents,
  };

  it('tells an analyst that only an officer can review a pending draft', async () => {
    stubApi(['Analyst'], workspace);
    renderApp('/cases/CASE-1');

    expect(await screen.findByText('Waiting for a Compliance Officer to review this draft.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Erase case data' })).not.toBeInTheDocument();
  });

  it('lets an officer approve a pending draft', async () => {
    const { calls } = stubApi(['Compliance Officer'], {
      ...workspace,
      'POST /cases/CASE-1/approve': caseRecord({ payload: { ...caseRecord().payload, status: 'approved' } }),
    });
    renderApp('/cases/CASE-1');

    fireEvent.click(await screen.findByRole('button', { name: 'Approve' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === '/cases/CASE-1/approve')).toBe(true));
  });

  it('shows the guardrail reason when an officer edit is refused', async () => {
    stubApi(['Compliance Officer'], {
      ...workspace,
      'POST /cases/CASE-1/edit': [400, { detail: 'citation check failed: T999 is not in the ledger' }],
    });
    renderApp('/cases/CASE-1');

    fireEvent.click(await screen.findByRole('button', { name: 'Edit narrative' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save edit' }));

    expect(await screen.findByText('400: citation check failed: T999 is not in the ledger')).toBeInTheDocument();
  });

  it('offers export only after approval and only to an officer', async () => {
    const approved = caseRecord({ payload: { ...caseRecord().payload, status: 'approved', approved_by: 'officer-1' } });
    stubApi(['Analyst'], { ...shared, 'GET /cases': [approved], 'GET /cases/CASE-1/audit': [] });
    const first = renderApp('/cases/CASE-1');
    await screen.findByText('Narrative');
    expect(screen.queryByRole('button', { name: 'Export approved SAR' })).not.toBeInTheDocument();
    first.unmount();

    stubApi(['Compliance Officer'], { ...shared, 'GET /cases': [approved], 'GET /cases/CASE-1/audit': [] });
    renderApp('/cases/CASE-1');
    expect(await screen.findByRole('button', { name: 'Export approved SAR' })).toBeInTheDocument();
  });

  it('keeps erase disabled until the officer confirms', async () => {
    stubApi(['Compliance Officer'], workspace);
    renderApp('/cases/CASE-1');

    // The accordion summary is also a button with this name; pick the MUI Button, not the summary.
    fireEvent.click(await screen.findByText('Erase case data', { selector: 'p' }));
    const erase = screen
      .getAllByRole('button', { name: 'Erase case data' })
      .find((el) => el.classList.contains('MuiButton-root'));
    expect(erase).toBeDefined();
    expect(erase).toBeDisabled();
    fireEvent.click(screen.getByRole('checkbox', { name: 'I understand this cannot be undone' }));
    expect(erase).toBeEnabled();
  });
});

describe('KYC screens', () => {
  it('lists screened customers with their alert and decision state', async () => {
    stubApi(['Analyst'], { 'GET /onboarding': kycList });
    renderApp('/kyc');

    expect(await screen.findByRole('table', { name: 'Screening history' })).toBeInTheDocument();
    expect(screen.getByText('Ana P*****')).toBeInTheDocument();
    expect(screen.getByRole('row', { name: 'Open screening KYC-1' })).toBeInTheDocument();
  });

  it('shows analysts that only an officer can decide', async () => {
    stubApi(['Analyst'], { 'GET /onboarding/KYC-1': kycRecord });
    renderApp('/kyc/KYC-1');

    expect(await screen.findByText('Awaiting officer decision')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Clear (officer)' })).not.toBeInTheDocument();
  });

  it('keeps Clear disabled until the reason is long enough and confirmed', async () => {
    stubApi(['Compliance Officer'], { 'GET /onboarding/KYC-1': kycRecord });
    renderApp('/kyc/KYC-1');

    const clear = await screen.findByRole('button', { name: 'Clear (officer)' });
    const reason = screen.getByRole('textbox', { name: /Reason for the decision/ });
    const confirm = screen.getByRole('checkbox', { name: 'I confirm this is my decision and the reason is accurate' });

    fireEvent.change(reason, { target: { value: 'short' } });
    fireEvent.click(confirm);
    expect(clear).toBeDisabled();

    fireEvent.change(reason, { target: { value: 'Documents match the watchlist entry checked' } });
    expect(clear).toBeEnabled();
  });
});
