import { fireEvent, screen, waitFor } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import type { KycCase } from '../api/kycApplications';
import { stubApi } from '../test/mockApi';
import { renderApp } from '../test/renderApp';

const base: KycCase = {
  id: 'kyc-0123456789ab',
  customer: { full_name: 'Priya Sample', mobile: '+********3210', document_type: 'other', id_verification: 'not_checked' },
  result: {
    alert: true,
    attributes: [
      {
        attribute: 'name',
        triggers_alert: true,
        status: 'alert',
        matches: [{ name: 'Sample Entity', score: 0.93, match_type: 'fuzzy' }],
        note: '',
      },
    ],
    notes: ['Synthetic note'],
  },
  photo_stored: false,
  decision: null,
};
const PATH = '/kyc/kyc-0123456789ab';
const GET = 'GET /onboarding/kyc-0123456789ab';
const DECIDE = 'POST /onboarding/kyc-0123456789ab/decision';
const REASON = /Reason for the decision/;

describe('KYC case page decision panel', () => {
  it('shows the stored result and a read-only notice to non-officers', async () => {
    stubApi(['Analyst'], { [GET]: base });
    renderApp(PATH);

    expect(await screen.findByText(/Sample Entity 93%/)).toBeInTheDocument();
    expect(screen.getByText('Synthetic note')).toBeInTheDocument();
    expect(screen.getByText(/Awaiting a Compliance Officer decision/)).toBeInTheDocument();
    expect(screen.getByText(/Neither Clear nor Escalate accepts or rejects the customer/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Clear' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Erase record' })).not.toBeInTheDocument();
  });

  it('shows an existing decision read-only', async () => {
    stubApi(['Compliance Officer'], { [GET]: { ...base, decision: { decision: 'clear', by: 'officer-1', reason: 'Name mismatch confirmed' } } });
    renderApp(PATH);

    expect(await screen.findByText(/Decision recorded: Clear by officer-1/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Clear' })).not.toBeInTheDocument();
  });

  it('requires a reason and a confirmation before sending the decision', async () => {
    const { calls } = stubApi(['Compliance Officer'], { [GET]: base, [DECIDE]: { ...base, decision: { decision: 'escalate', by: 'o', reason: 'r' } } });
    renderApp(PATH);

    const escalate = await screen.findByRole('button', { name: 'Escalate' });
    expect(escalate).toBeDisabled();
    fireEvent.change(screen.getByRole('textbox', { name: REASON }), { target: { value: '  Possible match to the list  ' } });
    fireEvent.click(escalate);
    expect(calls.some((c) => c.method === 'POST')).toBe(false);

    fireEvent.click(await screen.findByRole('button', { name: 'Confirm decision' }));
    await waitFor(() => expect(calls.some((c) => c.path.endsWith('/decision'))).toBe(true));
    expect(calls.find((c) => c.method === 'POST')?.body).toEqual({ decision: 'escalate', reason: 'Possible match to the list' });
  });

  it('shows the server field error on the reason', async () => {
    stubApi(['Compliance Officer'], { [GET]: base, [DECIDE]: [422, { detail: [{ field: 'reason', reason: 'must be 10 to 500 characters' }] }] });
    renderApp(PATH);

    fireEvent.change(await screen.findByRole('textbox', { name: REASON }), { target: { value: 'short' } });
    fireEvent.click(screen.getByRole('button', { name: 'Clear' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Confirm decision' }));

    expect(await screen.findByText('must be 10 to 500 characters')).toBeInTheDocument();
  });

  it('shows a 409 already-decided message', async () => {
    stubApi(['Compliance Officer'], { [GET]: base, [DECIDE]: [409, { detail: 'already decided' }] });
    renderApp(PATH);

    fireEvent.change(await screen.findByRole('textbox', { name: REASON }), { target: { value: 'Reviewed the match list' } });
    fireEvent.click(screen.getByRole('button', { name: 'Clear' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Confirm decision' }));

    expect(await screen.findByText(/409: already decided/)).toBeInTheDocument();
  });

  it('erases after confirmation and returns to the list', async () => {
    const { calls } = stubApi(['Compliance Officer'], { [GET]: base, 'DELETE /onboarding/kyc-0123456789ab': [200, null], 'GET /onboarding': { items: [], total: 0, pending_review: 0 } });
    renderApp(PATH);

    fireEvent.click(await screen.findByRole('button', { name: 'Erase record' }));
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false);
    fireEvent.click(await screen.findByRole('button', { name: 'Confirm erase' }));

    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE')).toBe(true));
    await expect(screen.findByRole('heading', { name: 'KYC' })).resolves.toBeInTheDocument();
  });
});
