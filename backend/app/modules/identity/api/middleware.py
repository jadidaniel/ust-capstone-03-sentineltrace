"""Session guard: CSRF on state-changing routes, idle renewal, and stale-cookie cleanup.

CSRF (FR-SEC-06). A POST, PUT, PATCH or DELETE under the API prefix that carries a valid session
cookie must also carry ``X-CSRF-Token`` equal to the token derived from that session
(``SessionCodec.csrf_token``), which the SPA reads from ``GET /auth/session``. A different
site cannot read that response, so it cannot set the header. Two cheaper checks run first: an
``Origin`` header that is not the configured origin is refused, and so is ``Sec-Fetch-Site:
cross-site``. A request with no valid session cookie has no authority to ride and falls through
to the route, which answers 401.

Idle timeout (FR-SEC-07). A successful response to a request with a valid cookie carries a
renewed cookie once the last-seen time is a minute old; the absolute expiry never moves. A 401
for a request that had a cookie clears it (idle, expired, or a role was removed).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Final

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp

from app.core.errors import problem_response
from app.core.session import CSRF_HEADER, SESSION_COOKIE, SessionCodec

_UNSAFE: Final[frozenset[str]] = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_RENEW_AFTER: Final[timedelta] = timedelta(minutes=1)


class SessionGuardMiddleware(BaseHTTPMiddleware):
    def __init__(
        self,
        app: ASGIApp,
        *,
        codec: SessionCodec,
        api_prefix: str = "/api/v1",
        allowed_origin: str | None = None,
    ) -> None:
        super().__init__(app)
        self._codec = codec
        self._prefix = api_prefix
        self._allowed_origin = allowed_origin

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        token = request.cookies.get(SESSION_COOKIE)
        claims = self._codec.verify(token) if token else None

        if (
            claims is not None
            and request.method in _UNSAFE
            and request.url.path.startswith(self._prefix)
        ):
            origin = request.headers.get("origin")
            if origin is not None and origin != self._allowed_origin:
                return problem_response(status=403, slug="csrf", title="Forbidden")
            if request.headers.get("sec-fetch-site", "").lower() == "cross-site":
                return problem_response(status=403, slug="csrf", title="Forbidden")
            if not self._codec.csrf_matches(claims, request.headers.get(CSRF_HEADER)):
                return problem_response(status=403, slug="csrf", title="Forbidden")

        response = await call_next(request)

        if token is not None and response.status_code == 401:
            response.delete_cookie(
                SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="strict"
            )
        elif (
            claims is not None
            and response.status_code < 400
            and not request.url.path.endswith("/auth/logout")
        ):
            now = datetime.now(UTC)
            if now - claims.last_seen >= _RENEW_AFTER:
                remaining = int((claims.expires_at - now).total_seconds())
                if remaining > 0:
                    response.set_cookie(
                        SESSION_COOKIE,
                        self._codec.renew(claims, now=now),
                        max_age=remaining,
                        path="/",
                        httponly=True,
                        secure=True,
                        samesite="strict",
                    )
        return response
