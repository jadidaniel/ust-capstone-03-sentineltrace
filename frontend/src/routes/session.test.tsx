import { fireEvent, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { renderApp } from '../test/renderApp';
import { stubApi, stubSession, TEST_CSRF } from '../test/mockApi';

const NO_DATA = { 'GET /findings': [], 'GET /screening': [], 'GET /transactions': [] };

describe('session handling (BFF cookie session)', () => {
  it('redirects a signed-out visitor from a signed-in screen to /login after one session check', async () => {
    const fetchMock = stubSession({ kind: 'signedOut' });
    const { router } = renderApp('/alerts');

    await waitFor(() => expect(router.state.location.pathname).toBe('/login'));
    expect(await screen.findByRole('heading', { level: 1, name: 'Sign in to SentinelTrace' })).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0]?.[0]).toBe('/api/v1/auth/session');
  });

  it('restores the session after a reload from the cookie, with no sign-in form', async () => {
    const { calls } = stubApi(['Compliance Officer'], NO_DATA);
    renderApp('/alerts');

    expect(await screen.findByText('Signed in as: Compliance Officer')).toBeInTheDocument();
    expect(calls[0]?.path).toBe('/auth/session');
    expect(calls[0]?.credentials).toBe('same-origin');
    expect(calls.some((c) => c.csrf !== null)).toBe(false); // only GETs so far
  });

  it('the sign-in button leaves for the backend, which redirects to the identity provider', async () => {
    stubSession({ kind: 'signedOut' });
    const assign = vi.fn();
    vi.stubGlobal('location', { ...window.location, assign });
    renderApp('/login');

    expect(screen.queryByLabelText(/Password/)).not.toBeInTheDocument();
    fireEvent.click(await screen.findByRole('button', { name: 'Sign in' }));

    expect(assign).toHaveBeenCalledWith('/api/v1/auth/login?return_to=%2Falerts');
  });

  it('shows a generic message after a failed sign-in and no reason from the provider', async () => {
    stubSession({ kind: 'signedOut' });
    renderApp('/login?error=signin_failed');

    expect(await screen.findByText(/Sign-in did not complete/)).toBeInTheDocument();
  });

  it('sends the CSRF token from the session on a state-changing call', async () => {
    const { calls } = stubApi(['Compliance Officer'], {
      ...NO_DATA,
      'POST /auth/logout': { end_session_url: null },
    });
    renderApp('/alerts');
    fireEvent.click(await screen.findByRole('button', { name: 'Sign out' }));

    await waitFor(() => expect(calls.some((c) => c.path === '/auth/logout')).toBe(true));
    expect(calls.find((c) => c.path === '/auth/logout')?.csrf).toBe(TEST_CSRF);
  });

  it('writes no token to localStorage, sessionStorage or cookies', async () => {
    const setItem = vi.spyOn(Storage.prototype, 'setItem');
    stubApi(['Analyst'], NO_DATA);
    renderApp('/alerts');

    await screen.findByRole('heading', { level: 1, name: 'Alerts' });
    expect(setItem).not.toHaveBeenCalled();
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);
    expect(document.cookie).toBe('');
  });

  it('sign out returns to /login when the provider has no end-session page', async () => {
    stubApi(['Analyst'], { ...NO_DATA, 'POST /auth/logout': { end_session_url: null } });
    const { router } = renderApp('/alerts');

    fireEvent.click(await screen.findByRole('button', { name: 'Sign out' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/login'));
    expect(await screen.findByRole('button', { name: 'Sign in' })).toBeInTheDocument();
  });

  it('sign out goes to the identity provider end-session page when there is one', async () => {
    stubApi(['Analyst'], {
      ...NO_DATA,
      'POST /auth/logout': { end_session_url: 'https://idp.example/logout?client_id=x' },
    });
    const assign = vi.fn();
    vi.stubGlobal('location', { ...window.location, assign });
    renderApp('/alerts');

    fireEvent.click(await screen.findByRole('button', { name: 'Sign out' }));
    await waitFor(() => expect(assign).toHaveBeenCalledWith('https://idp.example/logout?client_id=x'));
  });

  it('a 401 from a data call (idle timeout, role removed) sends the user to /login', async () => {
    stubApi(['Analyst'], { ...NO_DATA, 'GET /findings': [401, { title: 'Authentication required' }] });
    const { router } = renderApp('/alerts');

    await waitFor(() => expect(router.state.location.pathname).toBe('/login'));
  });

  it('drops a role the app does not know (deny by default)', async () => {
    stubApi(['Analyst'], {
      ...NO_DATA,
      'GET /auth/session': {
        user_id: 'u1',
        roles: ['analyst', 'model_risk_validator', 'root'],
        csrf_token: TEST_CSRF,
      },
    });
    renderApp('/alerts');

    expect(await screen.findByText('Signed in as: Analyst')).toBeInTheDocument();
  });
});
