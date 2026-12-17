// Hand-written API client. HAND-WRITTEN: the typed client will be generated
// from the backend OpenAPI document once it has stable schemas (TECH_SPEC 3).
//
// Session model (ARCHITECTURE 7.1, ADR-002): the browser holds only the
// HttpOnly session cookie, which JavaScript cannot read. Every call sends
// credentials, and no token is written to localStorage, sessionStorage or
// document.cookie.
//
// CSRF choice: the token is returned by GET /api/v1/auth/session and kept in
// module memory only (not in storage, not in a meta tag). It is sent as the
// X-CSRF-Token header on POST, PUT, PATCH and DELETE. A meta tag would need the
// BFF to inject it into the HTML shell, which the Vite dev server does not do.

export const API_BASE = '/api/v1';
export const CSRF_HEADER = 'X-CSRF-Token';

const STATE_CHANGING_METHODS = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);

let csrfToken: string | null = null;

export function setCsrfToken(token: string | null): void {
  csrfToken = token;
}

/** HTTP status 0 means the request never got a response (network error or unusable body). */
export class ApiError extends Error {
  readonly status: number;

  constructor(status: number) {
    // The message names the status only, never a field value (NFR-07).
    super(`Request failed with status ${status}`);
    this.name = 'ApiError';
    this.status = status;
  }
}

export async function apiRequest<T>(path: string, init: RequestInit = {}): Promise<T> {
  const method = (init.method ?? 'GET').toUpperCase();
  const headers = new Headers(init.headers);
  headers.set('Accept', 'application/json');
  if (STATE_CHANGING_METHODS.has(method) && csrfToken !== null) {
    headers.set(CSRF_HEADER, csrfToken);
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      ...init,
      method,
      headers,
      credentials: 'include',
    });
  } catch {
    throw new ApiError(0);
  }

  if (!response.ok) {
    throw new ApiError(response.status);
  }
  if (response.status === 204) {
    return undefined as T;
  }
  try {
    return (await response.json()) as T;
  } catch {
    // For example, a dev server that returns index.html for an unknown route.
    throw new ApiError(0);
  }
}
