"""HTTP routes of the identity module: BFF sign-in (FR-SEC-01, FR-SEC-06, FR-SEC-07).

Mounted under ``/api/v1/auth`` by ``app.main``. They need an ``IdentityRuntime`` on
``app.state.identity_runtime`` (see ``configure_identity``). Without one, or with no IdP
configured, sign-in answers 503: the module fails closed.

- ``GET  /auth/login``    redirect to the IdP (authorization code, PKCE S256, state, nonce)
- ``GET  /auth/callback`` check state, nonce and ID token, set the session cookie, redirect
- ``GET  /auth/session``  who is signed in, their roles from the database, and the CSRF token
- ``POST /auth/logout``   record the sign-out, clear the cookie, return the IdP end-session URL

The session cookie is ``HttpOnly``, ``Secure`` and ``SameSite=Strict``. The sign-in cookie that
carries state and nonce is ``SameSite=Lax``, because the IdP redirects back with a top-level
navigation from another site; it lives 10 minutes and is limited to the ``/auth`` path.
Responses carry ``Cache-Control: no-store``. Problems name a code, never a value.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Final

from fastapi import APIRouter, FastAPI, Query, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel

from app.core.errors import problem_response
from app.core.session import (
    LOGIN_COOKIE,
    LOGIN_TTL,
    SESSION_COOKIE,
    SessionCodec,
)
from app.modules.identity.api.middleware import SessionGuardMiddleware
from app.modules.identity.schemas import (
    Authenticated,
    OidcError,
    SignInFailedError,
    SignInOperations,
)

log = logging.getLogger(__name__)

AUTH_PATH: Final[str] = "/auth"
FAILURE_REDIRECT: Final[str] = "/login?error=signin_failed"
_NO_STORE: Final[dict[str, str]] = {"Cache-Control": "no-store"}

router = APIRouter(prefix=AUTH_PATH, tags=["auth"])


@dataclass(frozen=True)
class IdentityRuntime:
    """What the routes need. ``ops`` is None when no IdP is configured (routes answer 503)."""

    ops: SignInOperations | None
    authenticate: Callable[[Request], Authenticated | None]
    codec: SessionCodec | None


def configure_identity(
    app: FastAPI,
    runtime: IdentityRuntime,
    *,
    api_prefix: str = "/api/v1",
    allowed_origin: str | None = None,
) -> None:
    """Attach the runtime and, when sessions exist, the CSRF and idle-renewal middleware."""
    app.state.identity_runtime = runtime
    if runtime.codec is not None:
        app.add_middleware(
            SessionGuardMiddleware,
            codec=runtime.codec,
            api_prefix=api_prefix,
            allowed_origin=allowed_origin,
        )


def include_identity(app: FastAPI, prefix: str) -> None:
    app.include_router(router, prefix=prefix)


def _runtime(request: Request) -> IdentityRuntime | None:
    runtime = getattr(request.app.state, "identity_runtime", None)
    return runtime if isinstance(runtime, IdentityRuntime) else None


def _unavailable() -> Response:
    return problem_response(
        status=503, slug="unavailable", title="Sign-in is not configured", headers=_NO_STORE
    )


def _clear_cookies(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="strict")
    response.delete_cookie(
        LOGIN_COOKIE, path=f"/api/v1{AUTH_PATH}", secure=True, httponly=True, samesite="lax"
    )


@router.get("/login")
def login(
    request: Request, return_to: Annotated[str | None, Query(max_length=600)] = None
) -> Response:
    runtime = _runtime(request)
    if runtime is None or runtime.ops is None:
        return _unavailable()
    try:
        start = runtime.ops.begin(return_to)
    except OidcError as error:
        log.warning("sign-in could not start: %s", error.reason)
        return problem_response(
            status=502,
            slug="idp-unavailable",
            title="Identity provider unavailable",
            headers=_NO_STORE,
        )
    response = RedirectResponse(start.redirect_url, status_code=302, headers=_NO_STORE)
    response.set_cookie(
        LOGIN_COOKIE,
        start.login_cookie,
        max_age=int(LOGIN_TTL.total_seconds()),
        path=request.url.path.rsplit("/login", 1)[0],
        samesite="lax",
        httponly=True,
        secure=True,
    )
    return response


@router.get("/callback")
def callback(
    request: Request,
    code: Annotated[str | None, Query(max_length=2100)] = None,
    state: Annotated[str | None, Query(max_length=200)] = None,
) -> Response:
    runtime = _runtime(request)
    if runtime is None or runtime.ops is None or runtime.codec is None:
        return _unavailable()
    login_path = request.url.path.rsplit("/callback", 1)[0]
    try:
        result = runtime.ops.complete(
            code=code, state=state, login_cookie=request.cookies.get(LOGIN_COOKIE)
        )
    except SignInFailedError:
        failure = RedirectResponse(FAILURE_REDIRECT, status_code=302, headers=_NO_STORE)
        failure.delete_cookie(
            LOGIN_COOKIE, path=login_path, secure=True, httponly=True, samesite="lax"
        )
        return failure
    response = RedirectResponse(result.return_to, status_code=302, headers=_NO_STORE)
    response.set_cookie(
        SESSION_COOKIE,
        result.session_token,
        max_age=int(runtime.codec.max_age.total_seconds()),
        path="/",
        samesite="strict",
        httponly=True,
        secure=True,
    )
    response.delete_cookie(
        LOGIN_COOKIE, path=login_path, secure=True, httponly=True, samesite="lax"
    )
    return response


class SessionView(BaseModel):
    user_id: str
    roles: list[str]
    csrf_token: str
    expires_at: datetime
    idle_timeout_seconds: int


@router.get("/session", response_model=SessionView)
def session(request: Request) -> Response:
    runtime = _runtime(request)
    if runtime is None or runtime.codec is None:
        return _unavailable()
    caller = runtime.authenticate(request)
    claims = runtime.codec.verify(request.cookies.get(SESSION_COOKIE))
    if caller is None or claims is None:
        return problem_response(
            status=401, slug="unauthenticated", title="Authentication required", headers=_NO_STORE
        )
    view = SessionView(
        user_id=str(caller.user_id),
        roles=sorted(caller.roles),
        csrf_token=runtime.codec.csrf_token(claims),
        expires_at=claims.expires_at.astimezone(UTC),
        idle_timeout_seconds=int(runtime.codec.idle_timeout.total_seconds()),
    )
    return JSONResponse(content=view.model_dump(mode="json"), headers=_NO_STORE)


class LogoutView(BaseModel):
    end_session_url: str | None


@router.post("/logout", response_model=LogoutView)
def logout(request: Request) -> Response:
    """Clear the session. State-changing, so the guard middleware requires the CSRF header."""
    runtime = _runtime(request)
    if runtime is None or runtime.ops is None:
        return _unavailable()
    end_url = runtime.ops.sign_out(runtime.authenticate(request))
    response = JSONResponse(
        content=LogoutView(end_session_url=end_url).model_dump(mode="json"), headers=_NO_STORE
    )
    _clear_cookies(response)
    return response
