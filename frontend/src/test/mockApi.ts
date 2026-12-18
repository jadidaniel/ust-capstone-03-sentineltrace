import { vi } from 'vitest';
import { setAccessToken } from '../api/client';
import { setSession, type Session } from '../api/session';

export type SessionScenario = { kind: 'signedIn'; roles: string[] } | { kind: 'signedOut' };

const TEST_TOKEN = 'test-token';
const TEST_USER: Omit<Session, 'roles'> = { userId: 'test-user', displayName: 'Test User' };

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

/** Puts a session in memory (as a successful sign-in would) or clears it. No network call. */
export function stubSession(scenario: SessionScenario) {
  const fetchMock = vi.fn(async () => json({ detail: 'unexpected call in test' }, 500));
  vi.stubGlobal('fetch', fetchMock);
  setAccessToken(scenario.kind === 'signedIn' ? TEST_TOKEN : null);
  setSession(scenario.kind === 'signedIn' ? { ...TEST_USER, roles: scenario.roles } : null);
  return fetchMock;
}

export interface ApiCall {
  method: string;
  path: string;
  body: unknown;
  authorization: string | null;
}

// A route answer is either a JSON body (200) or [status, body].
export type RouteAnswer = unknown | [number, unknown];

// Offline API double for the screens. Keys are "METHOD /path" (path without the
// /api/v1 prefix). Unknown calls get a 404 and are recorded, so a test can
// assert that a button did NOT call the API.
export function stubApi(roles: string[], routes: Record<string, RouteAnswer>) {
  const calls: ApiCall[] = [];
  const fetchMock = vi.fn(async (input: string | URL | Request, init?: RequestInit) => {
    const raw = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
    const path = raw.replace(/^.*\/api\/v1/, '').replace(/\?.*$/, '');
    const method = (init?.method ?? 'GET').toUpperCase();
    // A multipart body is recorded as its fields (a file shows as its File object).
    const body =
      typeof init?.body === 'string'
        ? JSON.parse(init.body)
        : init?.body instanceof FormData
          ? Object.fromEntries(init.body.entries())
          : undefined;
    const authorization = new Headers(init?.headers).get('Authorization');
    calls.push({ method, path, body, authorization });

    const key = `${method} ${path}`;
    if (!(key in routes)) {
      return json({ detail: 'not found in test double' }, 404);
    }
    const answer = routes[key];
    if (answer instanceof Blob) {
      return new Response(answer, { status: 200, headers: { 'Content-Type': answer.type || 'image/png' } });
    }
    if (Array.isArray(answer) && answer.length === 2 && typeof answer[0] === 'number') {
      return json(answer[1], answer[0]);
    }
    return json(answer);
  });
  vi.stubGlobal('fetch', fetchMock);
  setAccessToken(TEST_TOKEN);
  setSession({ ...TEST_USER, roles });
  return { fetchMock, calls };
}
