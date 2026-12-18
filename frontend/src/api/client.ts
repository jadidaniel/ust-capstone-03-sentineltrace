// Hand-written API client. HAND-WRITTEN: the typed client will be generated
// from the backend OpenAPI document once it has stable schemas (TECH_SPEC 3).
//
// Demo session model: POST /auth/login (the existing FastAPI route) returns a
// bearer token. The token is kept in module memory only: not in localStorage,
// sessionStorage, a cookie or the URL. A page reload therefore ends the session
// and the user signs in again. Every call sends it as an Authorization header.
//
// This is a demo wiring, not the target design. ADR-002 and PRD FR-SEC-01 call
// for a BFF with an HttpOnly session cookie; that is still to be built.

export const API_BASE = '/api/v1';

let accessToken: string | null = null;

export function setAccessToken(token: string | null): void {
  accessToken = token;
}

export function hasAccessToken(): boolean {
  return accessToken !== null;
}

/**
 * HTTP status 0 means the request never got a response (network error or unusable body).
 * `detail` is the API's own sanitised reason (for example, which guardrail blocked an edit).
 * The API never echoes a field value in it; it is shown as text, never as HTML.
 */
export class ApiError extends Error {
  readonly status: number;
  readonly detail: string | undefined;
  /** Per-field problems from a 422 problem document: field name and a fixed rule sentence, never a value. */
  readonly fieldErrors: readonly { field: string; reason: string }[];

  constructor(status: number, detail?: string, fieldErrors: readonly { field: string; reason: string }[] = []) {
    // The message names the status only, never a field value (NFR-07).
    super(`Request failed with status ${status}`);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
    this.fieldErrors = fieldErrors;
  }
}

function fieldErrorsOf(body: unknown): { field: string; reason: string }[] {
  const errors = (body as { errors?: unknown } | null)?.errors;
  if (!Array.isArray(errors)) return [];
  return errors.flatMap((item: unknown) => {
    const { field, reason } = (item ?? {}) as { field?: unknown; reason?: unknown };
    return typeof field === 'string' && typeof reason === 'string' ? [{ field, reason }] : [];
  });
}

async function errorBody(
  response: Response,
): Promise<{ detail: string | undefined; fieldErrors: { field: string; reason: string }[] }> {
  try {
    const body: unknown = await response.json();
    const detail = (body as { detail?: unknown } | null)?.detail;
    // The capstone API reports a 422 as `detail: [{field, reason}]`; the production API as `errors`.
    const listed = Array.isArray(detail) ? fieldErrorsOf({ errors: detail }) : [];
    return {
      detail: typeof detail === 'string' ? detail : undefined,
      fieldErrors: listed.length > 0 ? listed : fieldErrorsOf(body),
    };
  } catch {
    return { detail: undefined, fieldErrors: [] };
  }
}

async function send(path: string, init: RequestInit, accept: string): Promise<Response> {
  const method = (init.method ?? 'GET').toUpperCase();
  const headers = new Headers(init.headers);
  headers.set('Accept', accept);
  if (accessToken !== null) {
    headers.set('Authorization', `Bearer ${accessToken}`);
  }
  if (accessToken === null && path !== '/auth/login') {
    // Nothing to send: treat it as signed out without a network call.
    throw new ApiError(401);
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, { ...init, method, headers });
  } catch {
    throw new ApiError(0);
  }

  if (!response.ok) {
    const { detail, fieldErrors } = await errorBody(response);
    throw new ApiError(response.status, detail, fieldErrors);
  }
  return response;
}

export async function apiRequest<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await send(path, init, 'application/json');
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

/** GET a binary body (for example a PNG) with the same bearer header and error handling. */
export async function apiBlob(path: string): Promise<Blob> {
  const response = await send(path, {}, 'image/*');
  try {
    return await response.blob();
  } catch {
    throw new ApiError(0);
  }
}
