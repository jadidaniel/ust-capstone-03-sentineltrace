// Hand-written API client. HAND-WRITTEN: the typed client will be generated
// from the backend OpenAPI document once it has stable schemas (TECH_SPEC 3).
//
// Session model (ADR-002, FR-SEC-01, FR-SEC-06): the backend is the BFF. It runs the OIDC
// sign-in and sets an HttpOnly, Secure, SameSite=Strict session cookie that this code can
// neither read nor write, so no token exists in the browser. Every call is sent with the cookie
// (credentials: 'same-origin'). State-changing calls also carry the CSRF token the session
// endpoint returned, in the X-CSRF-Token header. The CSRF token is held in module memory only:
// not in localStorage, sessionStorage, a cookie or the URL. A reload fetches it again from the
// session endpoint, so a reload does not sign the user out.

export const API_BASE = '/api/v1';
export const CSRF_HEADER = 'X-CSRF-Token';

const UNSAFE_METHODS = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);

let csrfToken: string | null = null;

export function setCsrfToken(token: string | null): void {
  csrfToken = token;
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
  if (csrfToken !== null && UNSAFE_METHODS.has(method)) {
    headers.set(CSRF_HEADER, csrfToken);
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, { ...init, method, headers, credentials: 'same-origin' });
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

/** GET a binary body (for example a PNG) with the same cookie and error handling. */
export async function apiBlob(path: string): Promise<Blob> {
  const response = await send(path, {}, 'image/*');
  try {
    return await response.blob();
  } catch {
    throw new ApiError(0);
  }
}
