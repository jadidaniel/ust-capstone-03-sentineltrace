import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError, apiRequest, CSRF_HEADER, setCsrfToken } from './client';
import { fetchSession } from './session';

describe('API client', () => {
  afterEach(() => {
    setCsrfToken(null);
    vi.unstubAllGlobals();
  });

  it('sends credentials on every call and no CSRF header on reads', async () => {
    const fetchMock = vi.fn(async () => new Response('{}', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);

    await apiRequest('/auth/session');

    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe('/api/v1/auth/session');
    expect(init.credentials).toBe('include');
    expect(new Headers(init.headers).has(CSRF_HEADER)).toBe(false);
  });

  it('adds the CSRF header on state-changing requests using the token from the session call', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify({ roles: ['Analyst'], csrfToken: 'abc' }), { status: 200 })),
    );
    await fetchSession();

    const fetchMock = vi.fn(async () => new Response(null, { status: 204 }));
    vi.stubGlobal('fetch', fetchMock);
    await apiRequest('/cases/1/comments', { method: 'POST' });

    const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(new Headers(init.headers).get(CSRF_HEADER)).toBe('abc');
  });

  it('maps HTTP errors and network failures to ApiError carrying the status only', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('x', { status: 403 })));
    await expect(apiRequest('/admin')).rejects.toMatchObject({ status: 403 });

    vi.stubGlobal('fetch', vi.fn(async () => Promise.reject(new TypeError('offline'))));
    await expect(apiRequest('/admin')).rejects.toBeInstanceOf(ApiError);
  });
});
