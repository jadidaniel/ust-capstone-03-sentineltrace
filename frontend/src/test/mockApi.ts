import { vi } from 'vitest';

export type SessionScenario =
  | { kind: 'signedIn'; roles: string[] }
  | { kind: 'unauthorised' }
  | { kind: 'notFound' }
  | { kind: 'network' };

// Offline fetch double. Every test stubs fetch, so the test run makes no network calls.
export function stubSession(scenario: SessionScenario) {
  const fetchMock = vi.fn(async (input: string | URL | Request) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
    if (!url.endsWith('/api/v1/auth/session')) {
      return new Response(JSON.stringify({ detail: 'unexpected call in test' }), { status: 500 });
    }
    switch (scenario.kind) {
      case 'signedIn':
        return new Response(JSON.stringify({ roles: scenario.roles, csrfToken: 'csrf-test-value' }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      case 'unauthorised':
        return new Response(JSON.stringify({ title: 'Unauthorized', status: 401 }), { status: 401 });
      case 'notFound':
        return new Response('Not Found', { status: 404 });
      case 'network':
        throw new TypeError('Failed to fetch');
    }
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}
