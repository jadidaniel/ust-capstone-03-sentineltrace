# ruff: noqa: ANN401  (prototype style; see README)
"""L1 gateway controls: P01 OIDC auth and virtual keys, P02 circuit breaker, P03 endpoint privacy.

Stdlib plus httpx (already in requirements.txt). No PyJWT.
Reasons in GuardrailViolation never contain tokens, keys, secrets or claim values.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import os
import threading
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.modules.ai_gateway.guardrails.middleware import (
    EXPECTED_AUDIENCE,
    GatewayState,
    GuardContext,
    GuardrailViolation,
)

# --------------------------------------------------------------------------- P01 config
OIDC_SECRET_ENV = "OIDC_HMAC_SECRET"  # env var holding the HS256 key (mock issuer in tests)  # noqa: S105  # name or test value, not a credential
OIDC_MIN_SECRET_BYTES = 32
EXPECTED_ISSUER = "https://mock-oidc.sentineltrace.local"
REQUIRED_SCOPE = "llm:invoke"
ALLOWED_SERVICES = frozenset({"router", "sar-drafter", "txn-analyzer", "sanctions-screen"})
ALLOWED_KEY_SCOPES = frozenset({REQUIRED_SCOPE})
VIRTUAL_KEY_PREFIX = "stk-vk-"

# --------------------------------------------------------------------------- P03 config
ZDR_HEADER = "X-Zero-Data-Retention"  # PLACEHOLDER: confirm the real header name with the provider
OLLAMA_INTERNAL_HOSTS_ENV = "OLLAMA_INTERNAL_HOSTS"  # comma list of internal-network hostnames
CLAUDE_HOST_ALLOWLIST = frozenset({"api.anthropic.com", "llmproxy.ustrnd.com"})
_RFC1918_NETS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
)


def _p01(reason: str) -> GuardrailViolation:
    return GuardrailViolation("P01", reason)


# --------------------------------------------------------------------------- P01 JWT (HS256)
def _b64url_decode(segment: str) -> bytes:
    try:
        padded = segment + "=" * (-len(segment) % 4)
        return base64.urlsafe_b64decode(padded.encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise _p01("malformed token") from exc


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _json_segment(segment: str) -> dict[str, Any]:
    try:
        value = json.loads(_b64url_decode(segment))
    except (ValueError, UnicodeDecodeError) as exc:
        raise _p01("malformed token") from exc
    if not isinstance(value, dict):
        raise _p01("malformed token")
    return value


def _scopes_from_claim(claim: Any) -> set[str]:
    if isinstance(claim, str):
        return set(claim.split())
    if isinstance(claim, list) and all(isinstance(s, str) for s in claim):
        return set(claim)
    return set()


def _sign(secret: str, signing_input: bytes) -> bytes:
    return hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()


def verify_jwt_hs256(
    token: str,
    secret: str,
    *,
    issuer: str = EXPECTED_ISSUER,
    audience: str = EXPECTED_AUDIENCE,
    required_scope: str = REQUIRED_SCOPE,
    now: float | None = None,
) -> dict[str, Any]:
    """Verify an HS256 JWT and return its claims. Raises P01 on any failure."""
    if not secret or len(secret.encode("utf-8")) < OIDC_MIN_SECRET_BYTES:
        raise _p01("OIDC secret not configured")  # fail closed
    parts = token.split(".")
    if len(parts) != 3:
        raise _p01("malformed token")
    header_b64, payload_b64, sig_b64 = parts
    header = _json_segment(header_b64)
    if header.get("alg") != "HS256":  # rejects alg=none and algorithm confusion
        raise _p01("unsupported token algorithm")
    expected = _sign(secret, f"{header_b64}.{payload_b64}".encode("ascii"))
    if not hmac.compare_digest(expected, _b64url_decode(sig_b64)):
        raise _p01("invalid token signature")
    claims = _json_segment(payload_b64)

    if claims.get("iss") != issuer:
        raise _p01("wrong token issuer")
    aud = claims.get("aud")
    if aud != audience and not (isinstance(aud, list) and audience in aud):
        raise _p01("wrong token audience")
    exp = claims.get("exp")
    if not isinstance(exp, (int, float)) or isinstance(exp, bool):
        raise _p01("token has no valid expiry")
    current = time.time() if now is None else now
    if current >= exp:
        raise _p01("token expired")
    if required_scope not in _scopes_from_claim(claims.get("scope")):
        raise _p01("required scope missing")
    return claims


def verify_bearer(
    token: str | None,
    *,
    secret: str | None = None,
    issuer: str = EXPECTED_ISSUER,
    audience: str = EXPECTED_AUDIENCE,
    required_scope: str = REQUIRED_SCOPE,
    now: float | None = None,
) -> dict[str, Any]:
    """Verify a bearer token (with or without a 'Bearer ' prefix).

    ``secret`` defaults to the OIDC_HMAC_SECRET env var. A missing token or a missing
    secret raises P01 (HTTP 401 in the PRD).
    """
    if token is None or not token.strip():
        raise _p01("missing bearer token")
    raw = token.strip()
    if raw[:7].lower() == "bearer ":
        raw = raw[7:].strip()
    key = os.getenv(OIDC_SECRET_ENV, "") if secret is None else secret
    return verify_jwt_hs256(
        raw, key, issuer=issuer, audience=audience, required_scope=required_scope, now=now
    )


def mint_test_token(
    *,
    secret: str,
    sub: str = "test-user",
    aud: str = EXPECTED_AUDIENCE,
    iss: str = EXPECTED_ISSUER,
    scope: str = REQUIRED_SCOPE,
    ttl_s: float = 300.0,
    now: float | None = None,
) -> str:
    """Mint an HS256 token from the mock issuer. For tests only."""
    issued = time.time() if now is None else now
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "iss": iss,
        "aud": aud,
        "sub": sub,
        "scope": scope,
        "iat": int(issued),
        "exp": issued + ttl_s,
    }
    h = _b64url_encode(json.dumps(header, sort_keys=True).encode("utf-8"))
    p = _b64url_encode(json.dumps(payload, sort_keys=True).encode("utf-8"))
    sig = _b64url_encode(_sign(secret, f"{h}.{p}".encode("ascii")))
    return f"{h}.{p}.{sig}"


def make_p01_check(
    get_token: Callable[[GuardContext], str | None],
    *,
    secret: str | None = None,
    now: Callable[[], float] = time.time,
) -> Callable[[GuardContext, GatewayState], None]:
    """Build a request-phase P01 check that reads the bearer token via ``get_token``."""

    def _check(ctx: GuardContext, st: GatewayState) -> None:
        verify_bearer(get_token(ctx), secret=secret, now=now())

    return _check


def _unwired_p01_check(ctx: GuardContext, st: GatewayState) -> None:
    # The GuardContext has no token field, so until the lead wires make_p01_check(...)
    # the default CHECKS entry fails closed.
    raise _p01("bearer token source not wired")


# --------------------------------------------------------------------------- P01 virtual keys
def _check_service_and_scope(service: str, scope: str) -> None:
    if service not in ALLOWED_SERVICES:
        raise _p01("unknown service for virtual key")
    if scope not in ALLOWED_KEY_SCOPES:
        raise _p01("scope not allowed for virtual key")


def derive_virtual_key(service: str, scope: str, master_secret: str) -> str:
    """Derive a per-service, per-scope virtual key from a master secret (HMAC-SHA256)."""
    _check_service_and_scope(service, scope)
    if not master_secret or len(master_secret.encode("utf-8")) < OIDC_MIN_SECRET_BYTES:
        raise _p01("virtual key master secret not configured")
    digest = hmac.new(master_secret.encode("utf-8"), f"{service}|{scope}".encode(), hashlib.sha256)
    return f"{VIRTUAL_KEY_PREFIX}{service}-{digest.hexdigest()[:40]}"


def check_virtual_key(key: str | None, service: str, scope: str, master_secret: str) -> None:
    """Raise P01 unless ``key`` is the virtual key derived for this service and scope."""
    if not key:
        raise _p01("missing virtual key")
    expected = derive_virtual_key(service, scope, master_secret)
    if not hmac.compare_digest(expected.encode("utf-8"), key.encode("utf-8")):
        raise _p01("virtual key does not match service scope")


# --------------------------------------------------------------------------- P02 circuit breaker
CLOSED, OPEN, HALF_OPEN = "closed", "open", "half_open"


class CircuitBreaker:
    """Closed -> open after N consecutive failures; open -> half_open after cooldown.

    Half-open lets exactly one probe through. A probe success closes the breaker;
    a probe failure re-opens it for another cooldown.
    """

    def __init__(
        self,
        failure_threshold: int = 3,
        cooldown_s: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if failure_threshold < 1:
            raise ValueError("failure_threshold must be >= 1")
        self._threshold = failure_threshold
        self._cooldown = cooldown_s
        self._clock = clock
        self._state = CLOSED
        self._failures = 0
        self._opened_at = 0.0
        self._probe_in_flight = False
        self._lock = threading.Lock()

    @property
    def state(self) -> str:
        with self._lock:
            self._maybe_half_open()
            return self._state

    def _maybe_half_open(self) -> None:
        if self._state == OPEN and self._clock() - self._opened_at >= self._cooldown:
            self._state = HALF_OPEN
            self._probe_in_flight = False

    def allow(self) -> bool:
        with self._lock:
            self._maybe_half_open()
            if self._state == CLOSED:
                return True
            if self._state == HALF_OPEN and not self._probe_in_flight:
                self._probe_in_flight = True
                return True
            return False

    def record_success(self) -> None:
        with self._lock:
            self._state = CLOSED
            self._failures = 0
            self._probe_in_flight = False

    def record_failure(self) -> None:
        with self._lock:
            if self._state == HALF_OPEN:
                self._open()
                return
            self._failures += 1
            if self._failures >= self._threshold:
                self._open()

    def _open(self) -> None:
        self._state = OPEN
        self._opened_at = self._clock()
        self._failures = 0
        self._probe_in_flight = False


def should_fallback(status_code: int | None, exc: BaseException | None) -> bool:
    """True when the primary (Claude) call failed in a way that should trip to Ollama.

    Covers timeouts, HTTP 429, HTTP 5xx and network errors. Other 4xx are the caller's
    fault and do not trip the breaker.
    """
    if exc is not None:
        return isinstance(
            exc,
            (TimeoutError, OSError, httpx.TimeoutException, httpx.TransportError),
        )
    if status_code is None:
        return False
    return status_code == 429 or 500 <= status_code <= 599


def call_with_fallback(
    breaker: CircuitBreaker,
    primary: Callable[[], tuple[int | None, Any]],
    fallback: Callable[[], Any],
) -> tuple[str, Any]:
    """Run ``primary`` through the breaker; on a fallback-worthy failure use ``fallback``.

    ``primary`` returns ``(status_code, body)`` or raises. Returns ``("primary", body)``
    or ``("fallback", body)``. Non-fallback exceptions are re-raised.
    """
    if not breaker.allow():
        return "fallback", fallback()
    try:
        status, body = primary()
    except Exception as exc:
        if should_fallback(None, exc):
            breaker.record_failure()
            return "fallback", fallback()
        raise
    if should_fallback(status, None):
        breaker.record_failure()
        return "fallback", fallback()
    breaker.record_success()
    return "primary", body


# --------------------------------------------------------------------------- P03 endpoints
def zdr_headers() -> dict[str, str]:
    """Headers to send on every Claude call to request zero data retention."""
    return {ZDR_HEADER: "true"}


def _hostname(url: str) -> str | None:
    candidate = url if "://" in url else f"http://{url}"
    try:
        return urlsplit(candidate).hostname
    except ValueError:
        return None


def _is_private_ollama_host(host: str) -> bool:
    if host in {"localhost", "127.0.0.1"}:
        return True
    # Compose service names on an internal-only network (e.g. "ollama") are not IPs.
    internal = {
        h.strip().lower() for h in os.getenv(OLLAMA_INTERNAL_HOSTS_ENV, "").split(",") if h.strip()
    }
    if host in internal:
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.version == 4 and any(ip in net for net in _RFC1918_NETS)


def assert_private_endpoints(claude_base_url: str, ollama_host: str) -> None:
    """Startup config check. Raises P03 unless both endpoints are allowed.

    Claude: https and host in CLAUDE_HOST_ALLOWLIST.
    Ollama: host is localhost, 127.0.0.1 or an RFC1918 IPv4 address.
    """
    parts = urlsplit(claude_base_url or "")
    if parts.scheme.lower() != "https":
        raise GuardrailViolation("P03", "Claude endpoint must use https")
    claude_host = (parts.hostname or "").lower()
    if claude_host not in CLAUDE_HOST_ALLOWLIST:
        raise GuardrailViolation("P03", "Claude endpoint host is not allowlisted")
    ollama = _hostname(ollama_host or "")
    if not ollama or not _is_private_ollama_host(ollama.lower()):
        raise GuardrailViolation("P03", "Ollama host must be localhost or a private address")


# --------------------------------------------------------------------------- pipeline export
CHECKS: list[tuple[int, str, str, Callable[[GuardContext, GatewayState], None]]] = [
    (1, "OIDC bearer and scope", "request", _unwired_p01_check),
]
