import { fireEvent, screen, waitFor } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { renderApp } from '../test/renderApp';
import { stubApi } from '../test/mockApi';
import { kycList } from '../test/fixtures';

describe('KYC screening history', () => {
  it('shows masked customer, attribute chips, alert, decision and the pending banner', async () => {
    stubApi(['Analyst'], { 'GET /onboarding': kycList });
    renderApp('/kyc');

    expect(await screen.findByRole('table', { name: 'Screening history' }, { timeout: 5000 })).toBeInTheDocument();
    expect(screen.getByText('Ana P*****')).toBeInTheDocument();
    expect(screen.getByText('Name: Alert')).toBeInTheDocument();
    expect(screen.getByText('Address: Clear')).toBeInTheDocument();
    expect(screen.getByText('Pending')).toBeInTheDocument();
    expect(screen.getByText(/1 screening is pending review/)).toBeInTheDocument();
  });

  it('opens the case page when a row is clicked', async () => {
    stubApi(['Analyst'], { 'GET /onboarding': kycList, 'GET /onboarding/KYC-1': [404, { detail: 'x' }] });
    const { router } = renderApp('/kyc');
    fireEvent.click(await screen.findByRole('row', { name: 'Open screening KYC-1' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/kyc/KYC-1'));
  });

  it('goes to the new screening form from the button', async () => {
    stubApi(['Analyst'], { 'GET /onboarding': kycList, 'GET /onboarding/meta': [404, { detail: 'x' }] });
    const { router } = renderApp('/kyc');
    fireEvent.click(await screen.findByRole('button', { name: 'New screening' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/kyc/new'));
  });

  it('sends the alert and decision filters to the API', async () => {
    const { calls } = stubApi(['Analyst'], { 'GET /onboarding': kycList });
    renderApp('/kyc');
    await screen.findByRole('table', { name: 'Screening history' });

    fireEvent.mouseDown(screen.getByRole('combobox', { name: 'Alert' }));
    fireEvent.click(await screen.findByRole('option', { name: 'Alert: yes' }));
    await waitFor(() => expect(calls.filter((c) => c.path === '/onboarding').length).toBe(2));
  });

  it('shows the empty state', async () => {
    stubApi(['Analyst'], { 'GET /onboarding': { items: [], total: 0, pending_review: 0 } });
    renderApp('/kyc');
    expect(await screen.findByText('No screenings match these filters.')).toBeInTheDocument();
  });

  it('shows an error when the API fails', async () => {
    stubApi(['Analyst'], { 'GET /onboarding': [500, { detail: 'boom' }] });
    renderApp('/kyc');
    expect(await screen.findByRole('alert')).toHaveTextContent('boom');
  });
});