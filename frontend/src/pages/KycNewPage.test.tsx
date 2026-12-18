import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { KycMeta, KycScreenResult } from '../api/kycApplications';
import { stubApi } from '../test/mockApi';
import { renderApp } from '../test/renderApp';

const meta: KycMeta = {
  countries: [
    { code: 'GB', name: 'United Kingdom' },
    { code: 'IN', name: 'India' },
  ],
  document_types: ['passport', 'pan_card', 'utility_bill', 'other'],
  doc_rules: {
    passport: { expiry: 'required_future', issuing_country: 'required' },
    pan_card: { expiry: 'none', issuing_country: 'IN' },
    utility_bill: { expiry: 'recent_3m', issuing_country: 'optional' },
    other: { expiry: 'optional', issuing_country: 'optional' },
  },
  id_verification: ['not_checked', 'verified_out_of_band', 'failed'],
  kyc_statuses: ['pending', 'verified', 'expired'],
};

const result: KycScreenResult = {
  id: 'kyc-0123456789ab',
  customer: { full_name: 'Priya Sample', mobile: '+********3210', document_type: 'other', id_verification: 'not_checked' },
  result: {
    alert: true,
    attributes: [
      {
        attribute: 'name',
        triggers_alert: true,
        status: 'match',
        matches: [{ entity_id: 'WL-002', name: 'Desmond Argent Trading Co', score: 0.93, match_type: 'fuzzy', signals: ['token_order'] }],
        note: '',
      },
      { attribute: 'image', triggers_alert: false, status: 'not_screened', matches: [], note: '' },
    ],
    notes: ['Possible alternate identity.'],
  },
  photo_stored: false,
  decision: null,
};

const base = { 'GET /onboarding/meta': meta };

function fillName(value: string): void {
  fireEvent.change(screen.getByRole('textbox', { name: /Full name/ }), { target: { value } });
}

async function choose(label: string, option: string): Promise<void> {
  fireEvent.mouseDown(screen.getByRole('combobox', { name: label }));
  fireEvent.click(await screen.findByRole('option', { name: option }));
}

function future(): string {
  const date = new Date();
  date.setFullYear(date.getFullYear() + 2);
  return date.toISOString().slice(0, 10);
}

describe('KYC new customer screening', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    Object.assign(URL, { createObjectURL: undefined, revokeObjectURL: undefined });
  });

  it('loads the dropdowns from /onboarding/meta', async () => {
    const { calls } = stubApi(['Analyst'], base);
    renderApp('/kyc/new');

    const form = await screen.findByRole('form', { name: 'New customer screening' });
    expect(calls.some((call) => call.method === 'GET' && call.path === '/onboarding/meta')).toBe(true);
    fireEvent.mouseDown(within(form).getByRole('combobox', { name: 'Country' }));
    expect(await screen.findByRole('option', { name: 'India (IN)' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'United Kingdom (GB)' })).toBeInTheDocument();
  });

  it('has no field for a government ID number', async () => {
    stubApi(['Analyst'], base);
    renderApp('/kyc/new');

    const form = await screen.findByRole('form', { name: 'New customer screening' });
    const labels = Array.from(form.querySelectorAll('label')).map((label) => label.textContent ?? '');

    expect(labels.length).toBeGreaterThan(3);
    expect(labels.filter((label) => /aadhaar|\bpan\b|ssn|licen[cs]e number|passport number|id number/i.test(label))).toEqual([]);
    expect(within(form).queryByPlaceholderText(/number/i)).not.toBeInTheDocument();
  });

  it('checks the name, mobile and passport rules before any request', async () => {
    const { calls } = stubApi(['Analyst'], base);
    renderApp('/kyc/new');
    await screen.findByRole('form', { name: 'New customer screening' });

    fillName('Priya 2nd');
    fireEvent.change(screen.getByRole('textbox', { name: /Mobile/ }), { target: { value: '12345' } });
    fireEvent.click(screen.getByRole('button', { name: 'Screen customer' }));

    expect(await screen.findByText('Full name must not contain digits.')).toBeInTheDocument();
    expect(screen.getByText(/international format/)).toBeInTheDocument();
    expect(screen.getByText('Select the issuing country of the passport.')).toBeInTheDocument();
    expect(screen.getByText('Enter the expiry date of the passport.')).toBeInTheDocument();
    expect(calls.some((call) => call.method === 'POST')).toBe(false);
  });

  it('posts the intake as a form and shows the alert as a lead for a human', async () => {
    const { calls } = stubApi(['Analyst'], { ...base, 'POST /onboarding/screen': [201, result] });
    renderApp('/kyc/new');
    await screen.findByRole('form', { name: 'New customer screening' });

    fillName('Priya Sample');
    await choose('Document type', 'Other');
    fireEvent.click(screen.getByRole('button', { name: 'Screen customer' }));

    const panel = await screen.findByRole('region', { name: 'Screening result' });
    expect(within(panel).getByText('Alert')).toBeInTheDocument();
    expect(within(panel).getByText(/Desmond Argent Trading Co 93%, Fuzzy \[token_order\]/)).toBeInTheDocument();
    expect(within(panel).getByText(/A Compliance Officer decides/)).toBeInTheDocument();
    expect(within(panel).getByText('Possible alternate identity.')).toBeInTheDocument();

    const post = calls.find((call) => call.method === 'POST');
    expect(post?.path).toBe('/onboarding/screen');
    const body = post?.body as Record<string, unknown>;
    expect(body.full_name).toBe('Priya Sample');
    expect(body.id_verification).toBe('not_checked');
    expect(body).not.toHaveProperty('photo');
    expect(Object.keys(body).filter((key) => /aadhaar|pan|ssn|passport_number|licen|id_number/i.test(key))).toEqual([]);
  });

  it('uploads the photo and says when face screening is off on the server', async () => {
    const { calls } = stubApi(['Analyst'], { ...base, 'POST /onboarding/screen': [201, result] });
    renderApp('/kyc/new');
    await screen.findByRole('form', { name: 'New customer screening' });

    fillName('Priya Sample');
    await choose('Document type', 'Other');
    const file = new File([new Uint8Array(500)], 'face.png', { type: 'image/png' });
    fireEvent.change(screen.getByLabelText('Customer photo'), { target: { files: [file] } });
    expect(await screen.findByText('face.png')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Screen customer' }));

    expect(await screen.findByText(/was not face-screened/)).toBeInTheDocument();
    const body = calls.find((call) => call.method === 'POST')?.body as Record<string, unknown>;
    expect(body.photo).toBeInstanceOf(File);
  });

  it('previews the chosen photo and removes it on request', async () => {
    // jsdom never loads images, so skip the size probe (it treats a missing Image as unknown size).
    vi.stubGlobal('Image', undefined);
    Object.assign(URL, { createObjectURL: () => 'blob:preview', revokeObjectURL: () => undefined });
    stubApi(['Analyst'], base);
    renderApp('/kyc/new');
    await screen.findByRole('form', { name: 'New customer screening' });

    const file = new File([new Uint8Array(500)], 'face.png', { type: 'image/png' });
    fireEvent.change(screen.getByLabelText('Customer photo'), { target: { files: [file] } });
    expect(await screen.findByAltText('Preview of the chosen customer photo')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Remove photo' }));
    expect(screen.queryByAltText('Preview of the chosen customer photo')).not.toBeInTheDocument();
    expect(screen.getByText('No photo chosen')).toBeInTheDocument();
  });

  it('rejects a photo that is too large or not an image, without calling the API', async () => {
    const { calls } = stubApi(['Analyst'], base);
    renderApp('/kyc/new');
    await screen.findByRole('form', { name: 'New customer screening' });

    const big = new File([new Uint8Array(2 * 1024 * 1024 + 1)], 'big.png', { type: 'image/png' });
    fireEvent.change(screen.getByLabelText('Customer photo'), { target: { files: [big] } });
    expect(await screen.findByText('The photo is larger than 2 MB.')).toBeInTheDocument();

    const text = new File(['hello'], 'note.txt', { type: 'text/plain' });
    fireEvent.change(screen.getByLabelText('Customer photo'), { target: { files: [text] } });
    expect(await screen.findByText('The photo must be a PNG or JPEG image.')).toBeInTheDocument();
    expect(calls.some((call) => call.method === 'POST')).toBe(false);
  });

  it('shows the server field errors (a 422 detail list) next to their fields, never the value', async () => {
    stubApi(['Analyst'], {
      ...base,
      'POST /onboarding/screen': [
        422,
        {
          detail: [
            { field: 'address', reason: 'address looks like it contains an ID number; ID numbers are not collected' },
            { field: 'photo', reason: 'photo is too blurred' },
          ],
        },
      ],
    });
    renderApp('/kyc/new');
    await screen.findByRole('form', { name: 'New customer screening' });

    fillName('Priya Sample');
    await choose('Document type', 'Other');
    fireEvent.click(screen.getByRole('button', { name: 'Screen customer' }));

    expect(await screen.findByText(/address looks like it contains an ID number/)).toBeInTheDocument();
    expect(screen.getByText('photo is too blurred')).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole('textbox', { name: /Address/ })).toBeInvalid());
  });

  it('applies the document rule: a PAN card is issued in India and has no expiry', async () => {
    stubApi(['Analyst'], base);
    renderApp('/kyc/new');
    await screen.findByRole('form', { name: 'New customer screening' });

    await choose('Document type', 'Pan card');

    await waitFor(() => expect(screen.getByLabelText('Document expiry')).toBeDisabled());
    expect(screen.getByText('This document has no expiry date.')).toBeInTheDocument();
  });

  it('accepts a passport with a future expiry once an issuing country is chosen', async () => {
    const { calls } = stubApi(['Analyst'], { ...base, 'POST /onboarding/screen': [201, result] });
    renderApp('/kyc/new');
    await screen.findByRole('form', { name: 'New customer screening' });

    fillName('Priya Sample');
    await choose('Issuing country', 'India (IN)');
    fireEvent.change(screen.getByLabelText('Document expiry'), { target: { value: future() } });
    fireEvent.click(screen.getByRole('button', { name: 'Screen customer' }));

    await screen.findByRole('region', { name: 'Screening result' });
    expect((calls.find((call) => call.method === 'POST')?.body as Record<string, string>).issuing_country).toBe('IN');
  });

  it('is reachable from the KYC list', async () => {
    stubApi(['Analyst'], { 'GET /onboarding': { items: [], total: 0, pending_review: 0 } });
    const { router } = renderApp('/kyc');

    fireEvent.click(await screen.findByRole('link', { name: 'Screen a new customer' }));

    await waitFor(() => expect(router.state.location.pathname).toBe('/kyc/new'));
  });
});
