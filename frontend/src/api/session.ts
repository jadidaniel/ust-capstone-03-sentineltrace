import { queryOptions } from '@tanstack/react-query';
import { apiRequest, ApiError, setAccessToken } from './client';

// The signed-in user as the screens see it. Roles come from the API's role
// ("officer" or "analyst"); the role is never chosen by the browser.
export interface Session {
  userId: string;
  displayName: string;
  roles: string[];
}

export const SESSION_QUERY_KEY = ['session'] as const;

interface LoginResponse {
  access_token: string;
  user_id: string;
  display_name?: string;
  role: string;
}

export function rolesFor(apiRole: string): string[] {
  return apiRole === 'officer' ? ['Compliance Officer'] : ['Analyst'];
}

/** Demo sign-in against POST /auth/login. Keeps the token in memory only. */
export async function signIn(username: string, password: string): Promise<Session> {
  const body = await apiRequest<LoginResponse>('/auth/login', {
    method: 'POST',
    body: JSON.stringify({ username, password }),
    headers: { 'Content-Type': 'application/json' },
  });
  if (typeof body.access_token !== 'string' || typeof body.user_id !== 'string') {
    throw new ApiError(0);
  }
  setAccessToken(body.access_token);
  return {
    userId: body.user_id,
    displayName: body.display_name || body.user_id,
    roles: rolesFor(body.role),
  };
}

// Current session, held in module memory with the token. Null when signed out.
let current: Session | null = null;

export function setSession(session: Session | null): void {
  current = session;
  if (session === null) setAccessToken(null);
}

export function signOut(): void {
  setSession(null);
}

export async function fetchSession(): Promise<Session> {
  if (current === null) {
    // No token: the route guard sends the user to /login.
    throw new ApiError(401);
  }
  return current;
}

export const sessionQueryOptions = queryOptions({
  queryKey: SESSION_QUERY_KEY,
  queryFn: fetchSession,
  staleTime: Infinity,
  retry: false,
});
