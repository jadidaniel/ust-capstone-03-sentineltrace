"""Signed session tokens for the BFF session cookie (FR-SEC-01, FR-SEC-07).

A token holds the IdP subject, the tenant and an absolute expiry, signed with HMAC-SHA256 using
the session key (a secret read from ``SESSION_KEY_FILE``). It holds no role: roles are read from
the database on every request, so removing a role takes effect at once (FR-SEC-02). The
sign-in flow that issues tokens (OIDC code with PKCE) is not built yet; this codec is what it
will use. Nothing here logs or returns a token or a key.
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


@dataclass(frozen=True)
class SessionClaims:
    subject: str
    tenant_id: uuid.UUID
    issued_at: datetime
    expires_at: datetime


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class SessionCodec:
    def __init__(self, key: bytes, *, max_age: timedelta = timedelta(hours=8)) -> None:
        if len(key) < 32:
            raise ValueError("session key must be at least 32 bytes")
        self._key = key
        self._max_age = max_age

    def _sign(self, body: str) -> str:
        return _b64(hmac.new(self._key, body.encode("ascii"), hashlib.sha256).digest())

    def issue(self, subject: str, tenant_id: uuid.UUID, *, now: datetime | None = None) -> str:
        issued = now or datetime.now(UTC)
        payload = {
            "sub": subject,
            "tid": str(tenant_id),
            "iat": int(issued.timestamp()),
            "exp": int((issued + self._max_age).timestamp()),
        }
        body = _b64(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
        return f"{body}.{self._sign(body)}"

    def verify(self, token: str | None, *, now: datetime | None = None) -> SessionClaims | None:
        """Return the claims, or None for a missing, forged, malformed or expired token."""
        if not token or token.count(".") != 1:
            return None
        body, signature = token.split(".")
        if not hmac.compare_digest(signature, self._sign(body)):
            return None
        try:
            payload = json.loads(_unb64(body))
            claims = SessionClaims(
                subject=str(payload["sub"]),
                tenant_id=uuid.UUID(str(payload["tid"])),
                issued_at=datetime.fromtimestamp(int(payload["iat"]), UTC),
                expires_at=datetime.fromtimestamp(int(payload["exp"]), UTC),
            )
        except (ValueError, KeyError, TypeError):
            return None
        if (now or datetime.now(UTC)) >= claims.expires_at:
            return None
        return claims
