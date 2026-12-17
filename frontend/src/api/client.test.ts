import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError, apiRequest, setAccessToken } from './client';

describe('API client (demo bearer token)', () => {
  afterEach(() => {
    setAccessToken(null);
    vi.unstubAllGlobals();
  });

  it('sends the token as a bearer header and no cookie or CSRF header', async () => {
    const fetchMock = vi.fn(async () => new Response('{}', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    setAccessToken('token-abc');

    await apiRequest('/findings');

    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe('/api/v1/findings');
    expect(new Headers(init.headers).get('Authorization')).toBe('Bearer token-abc');
    expect(init.credentials).toBeUndefined();
  });

  it('makes no network call when signed out, and fails with 401', async () => {
    const fetchMock = vi.fn(async () => new Response('{}', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);

    await expect(apiRequest('/findings')).rejects.toMatchObject({ status: 401 });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('keeps the API detail on the error but not in its message', async () => {
    setAccessToken('token-abc');
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify({ detail: 'citation check failed' }), { status: 400 })),
    );

    const error = await apiRequest('/cases/1/edit').catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 400, detail: 'citation check failed' });
    expect((error as Error).message).toBe('Request failed with status 400');
  });

  it('maps network failures to status 0', async () => {
    setAccessToken('token-abc');
    vi.stubGlobal('fetch', vi.fn(async () => Promise.reject(new TypeError('offline'))));
    await expect(apiRequest('/findings')).rejects.toMatchObject({ status: 0 });
  });
});
