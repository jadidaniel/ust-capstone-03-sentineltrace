"""Types the identity module's layers share (sign-in, FR-SEC-01 to FR-SEC-07).

No database or web-framework imports here: the API layer and the composition root depend on
these shapes, and the service layer implements them.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any, Protocol


class OidcError(Exception):
    """The IdP exchange failed. ``reason`` is a fixed code; it never carries a token or a code."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class SignInFailedError(Exception):
    """Sign-in was refused. ``reason`` is a fixed code for logs; the user sees a generic message."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class IdpIdentity:
    """A verified ID token: the subject and the claims the role mapping reads. Never stored."""

    subject: str
    claims: Mapping[str, Any]


class OidcClient(Protocol):
    """One OIDC provider, authorization code flow with PKCE. Real and fake clients implement it."""

    def authorization_url(
        self, *, redirect_uri: str, state: str, nonce: str, code_challenge: str
    ) -> str: ...

    def complete(
        self, *, code: str, redirect_uri: str, code_verifier: str, nonce: str
    ) -> IdpIdentity:
        """Exchange the code and verify the ID token. Raises ``OidcError``."""
        ...

    def end_session_url(self, *, post_logout_redirect_uri: str) -> str | None: ...


class Authenticated(Protocol):
    """The signed-in caller, as the composition root's session resolver returns it."""

    @property
    def user_id(self) -> uuid.UUID: ...

    @property
    def tenant_id(self) -> uuid.UUID: ...

    @property
    def roles(self) -> Collection[str]: ...


@dataclass(frozen=True)
class LoginStart:
    redirect_url: str
    login_cookie: str


@dataclass(frozen=True)
class LoginResult:
    session_token: str
    return_to: str


class SignInOperations(Protocol):
    def begin(self, return_to: str | None) -> LoginStart: ...

    def complete(
        self, *, code: str | None, state: str | None, login_cookie: str | None
    ) -> LoginResult:
        """Raises ``SignInFailedError`` (and records a failed-sign-in audit event)."""
        ...

    def sign_out(self, caller: Authenticated | None) -> str | None:
        """Record the sign-out and return the IdP's end-session URL, if it has one."""
        ...
