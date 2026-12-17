import { fireEvent, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { renderApp } from '../test/renderApp';
import { stubApi, stubSession } from '../test/mockApi';
import { setAccessToken } from '../api/client';
import { setSession } from '../api/session';

// Signed out, with the API double still in place for the sign-in call.
function signedOutWith(routes: Parameters<typeof stubApi>[1]) {
  const api = stubApi([], routes);
  setSession(null);
  setAccessToken(null);
  return api;
}

describe('session handling (demo bearer token)', () => {
  it('redirects a signed-out visitor from a signed-in screen to /login with no network call', async () => {
    const fetchMock = stubSession({ kind: 'signedOut' });
    const { router } = renderApp('/alerts');

    await waitFor(() => expect(router.state.location.pathname).toBe('/login'));
    expect(await screen.findByRole('heading', { level: 1, name: 'Sign in to SentinelTrace' })).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('signs in through the form, stores the token in memory and opens Alerts', async () => {
    const { calls } = signedOutWith({
      'POST /auth/login': {
        access_token: 'token-xyz',
        token_type: 'bearer',
        user_id: 'analyst-1',
        display_name: 'Analyst One',
        role: 'analyst',
      },
      'GET /findings': [],
      'GET /screening': [],
      'GET /transactions': [],
    });
    const { router } = renderApp('/login');

    fireEvent.change(await screen.findByLabelText(/User name/), { target: { value: 'analyst-1' } });
    fireEvent.change(screen.getByLabelText(/Password/), { target: { value: 'not-a-real-password' } });
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }));

    await waitFor(() => expect(router.state.location.pathname).toBe('/alerts'));
    const login = calls.find((c) => c.path === '/auth/login');
    expect(login?.body).toEqual({ username: 'analyst-1', password: 'not-a-real-password' });
    expect(await screen.findByText('Signed in as: Analyst One (Analyst)')).toBeInTheDocument();
    const findings = calls.find((c) => c.path === '/findings');
    expect(findings?.authorization).toBe('Bearer token-xyz');
  });

  it('shows the API refusal on a wrong password and stays on the login page', async () => {
    signedOutWith({ 'POST /auth/login': [401, { detail: 'Incorrect user name or password' }] });
    const { router } = renderApp('/login');

    fireEvent.change(await screen.findByLabelText(/User name/), { target: { value: 'analyst-1' } });
    fireEvent.change(screen.getByLabelText(/Password/), { target: { value: 'wrong-password-value' } });
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }));

    expect(await screen.findByText('Incorrect user name or password.')).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/login');
  });

  it('writes no token to localStorage, sessionStorage or cookies', async () => {
    const setItem = vi.spyOn(Storage.prototype, 'setItem');
    stubApi(['Analyst'], { 'GET /findings': [], 'GET /screening': [], 'GET /transactions': [] });
    renderApp('/alerts');

    await screen.findByRole('heading', { level: 1, name: 'Alerts' });
    expect(setItem).not.toHaveBeenCalled();
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);
    expect(document.cookie).toBe('');
  });

  it('sign out clears the session and returns to /login', async () => {
    stubApi(['Analyst'], { 'GET /findings': [], 'GET /screening': [], 'GET /transactions': [] });
    const { router } = renderApp('/alerts');

    fireEvent.click(await screen.findByRole('button', { name: 'Sign out' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/login'));
    expect(await screen.findByRole('button', { name: 'Sign in' })).toBeInTheDocument();
  });
});
