import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import type { KycApplicationResult, KycMeta } from '../api/kycApplications';
import { stubApi } from '../test/mockApi';
import { renderApp } from '../test/renderApp';

const meta: KycMeta = {
  document_types: ['passport', 'national_id', 'other'],
  kyc_statuses: ['pending', 'verified', 'expired'],
  attestation_statuses: ['verified', 'failed', 'not_checked'],
  products: ['current_account', 'savings'],
  channels: ['branch', 'online'],
  countries: [
    { code: 'GB', name: 'United Kingdom' },
    { code: 'IN', name: 'India' },
  ],
  face_threshold_calibrated: false,
};

const result: KycApplicationResult = {
  id: '11111111-1111-4111-8111-111111111111',
  status: 'screened',
  alert: true,
  alternate_identity: true,
  risk_rating: 'high',
  requires_human_decision: true,
  mobile_masked: '+********3210',
  screening: {
    attributes: [
      { attribute: 'name', triggers_alert: true, status: 'match', matches: [{ entity_id: 'WL-002', list_name: 'Desmond Argent Trading Co', score: 0.93 }], note: '' },
      { attribute: 'image', triggers_alert: false, status: 'not_screened', matches: [], note: 'image screening is not configured' },
    ],
    notes: [],
  },
  rating: {
    rating: 'high',
    score: 6,
    factors: [{ factor: 'screening_outcome', value: 'sanctioned_list_hit', points: 4, forces_high: true }],
  },
};

const base = { 'GET /kyc/meta': meta };

function fillName(value: string): void {
  fireEvent.change(screen.getByRole('textbox', { name: /Full name/ }), { target: { value } });
}

describe('KYC new customer screening', () => {
  it('has no field for a government ID number', async () => {
    stubApi(['Analyst'], base);
    renderApp('/kyc/new');

    const form = await screen.findByRole('form', { name: 'New customer screening' });
    const labels = Array.from(form.querySelectorAll('label')).map((label) => label.textContent ?? '');

    expect(labels.length).toBeGreaterThan(5);
    expect(labels.filter((label) => /aadhaar|\bpan\b|ssn|licen[cs]e number|passport number|id number/i.test(label))).toEqual([]);
    expect(within(form).queryByPlaceholderText(/number/i)).not.toBeInTheDocument();
  });

  it('refuses an empty name without calling the API', async () => {
    const { calls } = stubApi(['Analyst'], base);
    renderApp('/kyc/new');

    fireEvent.click(await screen.findByRole('button', { name: 'Screen customer' }));

    expect(await screen.findByText('Enter the customer name.')).toBeInTheDocument();
    expect(calls.some((call) => call.method === 'POST')).toBe(false);
  });

  it('posts the intake and shows the alert as a lead for a human, with the risk factors', async () => {
    const { calls } = stubApi(['Analyst'], { ...base, 'POST /kyc/applications': [201, result] });
    renderApp('/kyc/new');
    await screen.findByRole('form', { name: 'New customer screening' });

    fillName('Priya Sample');
    fireEvent.change(screen.getByRole('textbox', { name: /Aliases/ }), { target: { value: 'P. Sample\n\n' } });
    fireEvent.click(screen.getByRole('button', { name: 'Screen customer' }));

    const panel = await screen.findByRole('region', { name: 'Screening result' });
    expect(within(panel).getByText('Alert')).toBeInTheDocument();
    expect(within(panel).getByText('Possible alternate identity')).toBeInTheDocument();
    expect(within(panel).getByText(/A Compliance Officer decides/)).toBeInTheDocument();
    expect(within(panel).getByText(/Screening outcome: Sanctioned list hit \(4 points\)/)).toBeInTheDocument();

    const post = calls.find((call) => call.method === 'POST');
    expect(post?.path).toBe('/kyc/applications');
    const body = post?.body as Record<string, unknown>;
    expect(body.full_name).toBe('Priya Sample');
    expect(body.aliases).toEqual(['P. Sample']);
    expect(body).not.toHaveProperty('photo_base64');
    expect(Object.keys(body).filter((key) => /aadhaar|pan|ssn|passport_number|licen|id_number/i.test(key))).toEqual([]);
  });

  it('shows a server field error next to the field and never the submitted value', async () => {
    stubApi(['Analyst'], {
      ...base,
      'POST /kyc/applications': [
        422,
        { errors: [{ field: 'full_name', reason: 'full_name looks like it contains an ID number; ID numbers are not collected' }] },
      ],
    });
    renderApp('/kyc/new');
    await screen.findByRole('form', { name: 'New customer screening' });

    fillName('Priya ZZZ123');
    fireEvent.click(screen.getByRole('button', { name: 'Screen customer' }));

    expect(await screen.findByText(/looks like it contains an ID number/)).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole('textbox', { name: /Full name/ })).toBeInvalid());
  });

  it('is reachable from the KYC list', async () => {
    stubApi(['Analyst'], { 'GET /onboarding': { items: [], total: 0, pending_review: 0 } });
    const { router } = renderApp('/kyc');

    fireEvent.click(await screen.findByRole('link', { name: 'Screen a new customer' }));

    await waitFor(() => expect(router.state.location.pathname).toBe('/kyc/new'));
  });
});
