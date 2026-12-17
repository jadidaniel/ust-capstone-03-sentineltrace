import { screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { renderApp } from '../test/renderApp';
import { stubSession } from '../test/mockApi';

describe('session handling', () => {
  it('redirects to /login when the session call returns 401', async () => {
    stubSession({ kind: 'unauthorised' });
    const { router } = renderApp('/alerts');

    await waitFor(() => expect(router.state.location.pathname).toBe('/login'));
    expect(await screen.findByRole('heading', { level: 1, name: 'Sign in to SentinelTrace' })).toBeInTheDocument();
    expect(screen.queryByText(/could not be reached/)).not.toBeInTheDocument();
  });

  it('shows the login page with a clear message when the session route is missing (404)', async () => {
    stubSession({ kind: 'notFound' });
    const { router } = renderApp('/alerts');

    await waitFor(() => expect(router.state.location.pathname).toBe('/login'));
    expect(await screen.findByText(/could not be reached/)).toBeInTheDocument();
  });

  it('shows the login page with a clear message on a network error', async () => {
    stubSession({ kind: 'network' });
    const { router } = renderApp('/audit');

    await waitFor(() => expect(router.state.location.pathname).toBe('/login'));
    expect(await screen.findByText(/could not be reached/)).toBeInTheDocument();
  });

  it('the sign-in control is a full navigation link to the BFF login route', async () => {
    renderApp('/login');

    const button = await screen.findByRole('link', { name: 'Sign in' });
    expect(button).toHaveAttribute('href', '/api/v1/auth/login');
  });

  it('writes no token to localStorage, sessionStorage, cookies or any storage setter', async () => {
    const setItem = vi.spyOn(Storage.prototype, 'setItem');
    stubSession({ kind: 'signedIn', roles: ['Analyst'] });
    renderApp('/alerts');

    await screen.findByRole('heading', { level: 1, name: 'Alerts' });
    expect(setItem).not.toHaveBeenCalled();
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);
    expect(document.cookie).toBe('');
  });
});
