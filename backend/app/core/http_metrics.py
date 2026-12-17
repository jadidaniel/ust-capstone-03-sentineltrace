"""HTTP request timing (TECH_SPEC section 10: http_request_duration_seconds).

The ``route`` label is the route template (``/api/v1/cases/{case_id}``), never the raw
path, so IDs do not become label values. Unmatched paths are labelled ``unmatched``.
The ``method`` label is one of a fixed set; anything else is ``OTHER``. The status
label is the class (``2xx``), not the code.

Pure ASGI, so streamed responses are timed to their end.
"""

import time
from collections.abc import Callable
from typing import Any, Final

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.telemetry import Instruments

UNMATCHED_ROUTE: Final[str] = "unmatched"
_KNOWN_METHODS: Final[frozenset[str]] = frozenset(
    {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}
)


def status_class(status_code: int) -> str:
    if 100 <= status_code <= 599:
        return f"{status_code // 100}xx"
    return "unknown"


def route_template(scope: Scope) -> str:
    """Template of the route Starlette matched, or ``unmatched``."""
    route: Any = scope.get("route")
    path = getattr(route, "path", None)
    return path if isinstance(path, str) else UNMATCHED_ROUTE


class HttpMetricsMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        *,
        instruments: Instruments,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self.app = app
        self.instruments = instruments
        self.clock = clock

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = self.clock()
        status_code = 500  # used if the app fails before it starts a response

        async def send_capturing_status(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
            await send(message)

        try:
            await self.app(scope, receive, send_capturing_status)
        finally:
            method = scope.get("method", "")
            self.instruments.http_request_duration_seconds.record(
                self.clock() - started,
                {
                    "route": route_template(scope),
                    "method": method if method in _KNOWN_METHODS else "OTHER",
                    "status_class": status_class(status_code),
                },
            )
