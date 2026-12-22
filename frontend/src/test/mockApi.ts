import { vi } from 'vitest';

export type SessionScenario = { kind: 'signedIn'; roles: string[] } | { kind: 'signedOut' };

export const TEST_CSRF = 'test-csrf-token';
const TEST_USER_ID = 'test-user';

// UI role labels back to the role values the API sends.
const API_ROLES: Record<string, string> = {
  Analyst: 'analyst',
  'Senior Investigator': 'senior_investigator',
  'Compliance Officer': 'compliance_officer',
  Admin: 'admin',
  Auditor: 'auditor',
  'Platform Operator': 'platform_operator',
};

/** The body GET /auth/session returns for a signed-in user with these UI roles. */
export function sessionBody(roles: string[]) {
  return {
    user_id: TEST_USER_ID,
    roles: roles.map((role) => API_ROLES[role] ?? role),
    csrf_token: TEST_CSRF,
    expires_at: '2099-01-01T00:00:00Z',
    idle_timeout_seconds: 1800,
  };
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

/**
 * Stubs the session endpoint only: signed in (cookie valid, roles as given) or signed out (401).
 * Any other call answers 500, so a test sees an unexpected request.
 */
export function stubSession(scenario: SessionScenario) {
  const fetchMock = vi.fn(async (input: string | URL | Request) => {
    const raw = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
    if (raw.endsWith('/api/v1/auth/session')) {
      return scenario.kind === 'signedIn'
        ? json(sessionBody(scenario.roles))
        : json({ title: 'Authentication required', status: 401 }, 401);
    }
    return json({ detail: 'unexpected call in test' }, 500);
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

export interface ApiCall {
  method: string;
  path: string;
  body: unknown;
  /** The X-CSRF-Token header the call carried, or null. */
  csrf: string | null;
  credentials: RequestCredentials | undefined;
}

// A route answer is either a JSON body (200) or [status, body].
export type RouteAnswer = unknown | [number, unknown];

// Offline API double for the screens, signed in with the given UI roles (GET /auth/session
// answers unless a test overrides it). Keys are "METHOD /path" (path without the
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
    const csrf = new Headers(init?.headers).get('X-CSRF-Token');
    calls.push({ method, path, body, csrf, credentials: init?.credentials });

    const key = `${method} ${path}`;
    if (key === 'GET /auth/session' && !(key in routes)) {
      return json(sessionBody(roles));
    }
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
  return { fetchMock, calls };
}
