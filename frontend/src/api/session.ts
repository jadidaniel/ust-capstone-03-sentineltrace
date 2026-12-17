import { queryOptions } from '@tanstack/react-query';
import { apiRequest, setCsrfToken } from './client';

export interface Session {
  roles: string[];
  csrfToken: string;
}

export const SESSION_QUERY_KEY = ['session'] as const;

function parseSession(body: unknown): Session {
  if (
    typeof body !== 'object' ||
    body === null ||
    !Array.isArray((body as { roles?: unknown }).roles) ||
    !(body as { roles: unknown[] }).roles.every((role) => typeof role === 'string') ||
    typeof (body as { csrfToken?: unknown }).csrfToken !== 'string'
  ) {
    throw new Error('Unexpected session response');
  }
  const { roles, csrfToken } = body as Session;
  return { roles, csrfToken };
}

export async function fetchSession(): Promise<Session> {
  const session = parseSession(await apiRequest<unknown>('/auth/session'));
  setCsrfToken(session.csrfToken);
  return session;
}

export const sessionQueryOptions = queryOptions({
  queryKey: SESSION_QUERY_KEY,
  queryFn: fetchSession,
  staleTime: 60_000,
  retry: false,
});
