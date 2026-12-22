"""Signed session tokens for the BFF session cookie (FR-SEC-01, FR-SEC-06, FR-SEC-07).

A token holds the IdP subject, the tenant, an absolute expiry and a last-seen time, signed with
HMAC-SHA256 using the session key (a secret read from ``SESSION_KEY_FILE``). It holds no role:
roles are read from the database on every request, so removing a role takes effect at once
(FR-SEC-02).

Two limits apply. The absolute expiry (8 h by default) is fixed when the token is issued and a
renewal never moves it. The idle timeout (30 min by default) is measured from ``last_seen``,
which ``renew`` advances; a token idle for longer is refused.

The same key signs two more values, each under its own domain prefix so one can never be
accepted as another: the short-lived sign-in transaction cookie (state, nonce, return path) and
the CSRF token (derived from the session, never stored). The PKCE verifier is also derived from
the key and the state, so it is never held by the browser. Nothing here logs or returns a key.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

SESSION_COOKIE = "st_session"
LOGIN_COOKIE = "st_login"
CSRF_HEADER = "X-CSRF-Token"

DEFAULT_MAX_AGE = timedelta(hours=8)
DEFAULT_IDLE_TIMEOUT = timedelta(minutes=30)
LOGIN_TTL = timedelta(minutes=10)


@dataclass(frozen=True)
class SessionClaims:
    subject: str
    tenant_id: uuid.UUID
    issued_at: datetime
    expires_at: datetime
    last_seen: datetime


@dataclass(frozen=True)
class LoginTransaction:
    """What the callback needs to check: the state it sent, the nonce and where to return."""

    state: str
    nonce: str
    return_to: str


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class SessionCodec:
    def __init__(
        self,
        key: bytes,
        *,
        max_age: timedelta = DEFAULT_MAX_AGE,
        idle_timeout: timedelta = DEFAULT_IDLE_TIMEOUT,
    ) -> None:
        if len(key) < 32:
            raise ValueError("session key must be at least 32 bytes")
        if idle_timeout <= timedelta(0) or max_age <= timedelta(0):
            raise ValueError("session lifetimes must be positive")
        self._key = key
        self._max_age = max_age
        self._idle_timeout = idle_timeout

    @property
    def max_age(self) -> timedelta:
        return self._max_age

    @property
    def idle_timeout(self) -> timedelta:
        return self._idle_timeout

    def _mac(self, purpose: str, body: str) -> str:
        message = f"{purpose}|{body}".encode("ascii") if purpose else body.encode("ascii")
        return _b64(hmac.new(self._key, message, hashlib.sha256).digest())

    def _sign(self, body: str) -> str:
        # Session tokens keep the original, unprefixed signature input.
        return self._mac("", body)

    # ------------------------------------------------------------------- session token

    def _encode(self, claims: SessionClaims) -> str:
        payload = {
            "sub": claims.subject,
            "tid": str(claims.tenant_id),
            "iat": int(claims.issued_at.timestamp()),
            "exp": int(claims.expires_at.timestamp()),
            "seen": int(claims.last_seen.timestamp()),
        }
        body = _b64(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
        return f"{body}.{self._sign(body)}"

    def issue(self, subject: str, tenant_id: uuid.UUID, *, now: datetime | None = None) -> str:
        issued = now or datetime.now(UTC)
        return self._encode(
            SessionClaims(
                subject=subject,
                tenant_id=tenant_id,
                issued_at=issued,
                expires_at=issued + self._max_age,
                last_seen=issued,
            )
        )

    def renew(self, claims: SessionClaims, *, now: datetime | None = None) -> str:
        """Same session, last-seen moved to ``now``. The absolute expiry does not move."""
        seen = now or datetime.now(UTC)
        return self._encode(
            SessionClaims(
                subject=claims.subject,
                tenant_id=claims.tenant_id,
                issued_at=claims.issued_at,
                expires_at=claims.expires_at,
                last_seen=seen,
            )
        )

    def verify(self, token: str | None, *, now: datetime | None = None) -> SessionClaims | None:
        """Return the claims, or None for a missing, forged, malformed, expired or idle token."""
        if not token or not token.isascii() or token.count(".") != 1:
            return None
        body, signature = token.split(".")
        if not hmac.compare_digest(signature, self._sign(body)):
            return None
        try:
            payload = json.loads(_unb64(body))
            issued_at = datetime.fromtimestamp(int(payload["iat"]), UTC)
            claims = SessionClaims(
                subject=str(payload["sub"]),
                tenant_id=uuid.UUID(str(payload["tid"])),
                issued_at=issued_at,
                expires_at=datetime.fromtimestamp(int(payload["exp"]), UTC),
                # A token from before the idle timeout existed counts as seen when issued.
                last_seen=datetime.fromtimestamp(int(payload.get("seen", payload["iat"])), UTC),
            )
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError, OSError):
            return None
        current = now or datetime.now(UTC)
        if current >= claims.expires_at:
            return None
        if current - claims.last_seen >= self._idle_timeout:
            return None
        return claims

    # ------------------------------------------------------------------------------ CSRF

    def csrf_token(self, claims: SessionClaims) -> str:
        """The CSRF token for a session. Derived, not stored; it dies with the session.

        It does not change when the session is renewed (it uses the issue time, not last-seen).
        """
        material = f"{claims.subject}|{claims.tenant_id}|{int(claims.issued_at.timestamp())}"
        return self._mac("csrf", material)

    def csrf_matches(self, claims: SessionClaims, presented: str | None) -> bool:
        if not presented:
            return False
        return hmac.compare_digest(presented.encode("utf-8"), self.csrf_token(claims).encode())

    # ------------------------------------------------------------ sign-in transaction

    def issue_login(self, transaction: LoginTransaction, *, now: datetime | None = None) -> str:
        issued = now or datetime.now(UTC)
        payload = {
            "s": transaction.state,
            "n": transaction.nonce,
            "r": transaction.return_to,
            "exp": int((issued + LOGIN_TTL).timestamp()),
        }
        body = _b64(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
        return f"{body}.{self._mac('login', body)}"

    def verify_login(
        self, token: str | None, *, now: datetime | None = None
    ) -> LoginTransaction | None:
        if not token or not token.isascii() or token.count(".") != 1:
            return None
        body, signature = token.split(".")
        if not hmac.compare_digest(signature, self._mac("login", body)):
            return None
        try:
            payload = json.loads(_unb64(body))
            expires = datetime.fromtimestamp(int(payload["exp"]), UTC)
            transaction = LoginTransaction(
                state=str(payload["s"]), nonce=str(payload["n"]), return_to=str(payload["r"])
            )
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError, OSError):
            return None
        if (now or datetime.now(UTC)) >= expires:
            return None
        return transaction

    def pkce_verifier(self, state: str) -> str:
        """The PKCE code verifier for a sign-in, derived from the key and the state (43 chars).

        The browser never holds it, so a copy of the sign-in cookie does not reveal it.
        """
        return self._mac("pkce", state)
