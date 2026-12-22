import { queryOptions } from '@tanstack/react-query';
import { API_BASE, apiRequest, ApiError, setCsrfToken } from './client';

// The signed-in user as the screens see it. Roles come from the API, which reads them from its
// database on every request; the browser never chooses them. The API stores no name, so the
// header shows roles only.
export interface Session {
  userId: string;
  roles: string[];
}

export const SESSION_QUERY_KEY = ['session'] as const;

interface SessionResponse {
  user_id: string;
  roles: string[];
  csrf_token: string;
}

interface LogoutResponse {
  end_session_url: string | null;
}

// App role values from the API to the labels the screens use. A role this map does not know is
// dropped: deny by default.
const ROLE_LABELS: Record<string, string> = {
  analyst: 'Analyst',
  senior_investigator: 'Senior Investigator',
  compliance_officer: 'Compliance Officer',
  admin: 'Admin',
  auditor: 'Auditor',
  platform_operator: 'Platform Operator',
};

export function rolesFor(apiRoles: readonly string[]): string[] {
  return apiRoles.flatMap((role) => (role in ROLE_LABELS ? [ROLE_LABELS[role] as string] : []));
}

/** Start sign-in: a full-page redirect to the backend, which redirects to the identity provider. */
export function startSignIn(returnTo = '/alerts'): void {
  window.location.assign(`${API_BASE}/auth/login?return_to=${encodeURIComponent(returnTo)}`);
}

/** The current session from the session cookie, or a 401 ApiError when signed out or timed out. */
export async function fetchSession(): Promise<Session> {
  const body = await apiRequest<SessionResponse>('/auth/session');
  if (
    typeof body?.user_id !== 'string' ||
    typeof body.csrf_token !== 'string' ||
    !Array.isArray(body.roles)
  ) {
    throw new ApiError(0);
  }
  setCsrfToken(body.csrf_token);
  return { userId: body.user_id, roles: rolesFor(body.roles.filter((r) => typeof r === 'string')) };
}

/**
 * Sign out: the backend records it and clears the cookie. When the identity provider has an
 * end-session page, its address comes back and the browser goes there to end that session too.
 * Returns that address, or null. The CSRF token is dropped either way.
 */
export async function signOut(): Promise<string | null> {
  try {
    const body = await apiRequest<LogoutResponse>('/auth/logout', { method: 'POST' });
    return typeof body?.end_session_url === 'string' ? body.end_session_url : null;
  } catch {
    // Already signed out (401) or the API is unreachable: the local state is cleared regardless.
    return null;
  } finally {
    setCsrfToken(null);
  }
}

export const sessionQueryOptions = queryOptions({
  queryKey: SESSION_QUERY_KEY,
  queryFn: fetchSession,
  staleTime: Infinity,
  retry: false,
});
