import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError, apiRequest, setCsrfToken } from './client';

function lastCall(fetchMock: ReturnType<typeof vi.fn>): [string, RequestInit] {
  return fetchMock.mock.calls[0] as unknown as [string, RequestInit];
}

describe('API client (cookie session, CSRF header)', () => {
  afterEach(() => {
    setCsrfToken(null);
    vi.unstubAllGlobals();
  });

  it('sends the session cookie, never an Authorization header', async () => {
    const fetchMock = vi.fn(async () => new Response('{}', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    setCsrfToken('csrf-abc');

    await apiRequest('/findings');

    const [url, init] = lastCall(fetchMock);
    expect(url).toBe('/api/v1/findings');
    expect(init.credentials).toBe('same-origin');
    expect(new Headers(init.headers).get('Authorization')).toBeNull();
  });

  it('adds the CSRF header on state-changing calls only', async () => {
    const fetchMock = vi.fn(async () => new Response('{}', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    setCsrfToken('csrf-abc');

    await apiRequest('/findings');
    expect(new Headers(lastCall(fetchMock)[1].headers).get('X-CSRF-Token')).toBeNull();

    for (const method of ['POST', 'PUT', 'PATCH', 'DELETE']) {
      fetchMock.mockClear();
      await apiRequest('/cases/1/edit', { method });
      expect(new Headers(lastCall(fetchMock)[1].headers).get('X-CSRF-Token')).toBe('csrf-abc');
    }
  });

  it('sends no CSRF header before a session has supplied one', async () => {
    const fetchMock = vi.fn(async () => new Response('{}', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);

    await apiRequest('/auth/logout', { method: 'POST' });

    expect(new Headers(lastCall(fetchMock)[1].headers).get('X-CSRF-Token')).toBeNull();
  });

  it('puts no credential in the URL or in browser storage', async () => {
    const fetchMock = vi.fn(async () => new Response('{}', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    setCsrfToken('csrf-abc');

    await apiRequest('/cases', { method: 'POST' });

    expect(lastCall(fetchMock)[0]).not.toContain('csrf');
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);
    expect(document.cookie).toBe('');
  });

  it('keeps the API detail on the error but not in its message', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify({ detail: 'citation check failed' }), { status: 400 })),
    );

    const error = await apiRequest('/cases/1/edit').catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 400, detail: 'citation check failed' });
    expect((error as Error).message).toBe('Request failed with status 400');
  });

  it('maps a 401 to an ApiError with status 401', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{}', { status: 401 })));
    await expect(apiRequest('/findings')).rejects.toMatchObject({ status: 401 });
  });

  it('maps network failures to status 0', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => Promise.reject(new TypeError('offline'))));
    await expect(apiRequest('/findings')).rejects.toMatchObject({ status: 0 });
  });
});
