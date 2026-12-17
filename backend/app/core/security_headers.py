"""Security headers on every HTTP response (TECH_SPEC section 3).

Implemented as a pure ASGI middleware so the headers are attached to the
response start message, including streamed responses.
"""

from typing import Any, Final

from starlette.types import ASGIApp, Message, Receive, Scope, Send

SECURITY_HEADERS: Final[dict[str, str]] = {
    # JSON API: nothing may be loaded, framed or used as a base URL.
    "content-security-policy": "default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
    "strict-transport-security": "max-age=31536000; includeSubDomains",
    "x-content-type-options": "nosniff",
    "cache-control": "no-store",
    "referrer-policy": "no-referrer",
    "x-frame-options": "DENY",
}

_HEADER_NAMES: Final[frozenset[bytes]] = frozenset(
    name.encode("latin-1") for name in SECURITY_HEADERS
)
_HEADER_PAIRS: Final[list[tuple[bytes, bytes]]] = [
    (name.encode("latin-1"), value.encode("latin-1")) for name, value in SECURITY_HEADERS.items()
]


class SecurityHeadersMiddleware:
    """Set the TECH_SPEC section 3 headers, replacing any value the route set."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                kept: list[Any] = [
                    (name, value)
                    for name, value in message.get("headers", [])
                    if name.lower() not in _HEADER_NAMES
                ]
                message["headers"] = kept + _HEADER_PAIRS
            await send(message)

        await self.app(scope, receive, send_with_headers)
