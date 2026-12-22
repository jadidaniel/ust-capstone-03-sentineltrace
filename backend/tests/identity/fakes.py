"""A fake OIDC provider for tests: no network, no real IdP.

``FakeOidc`` implements the ``OidcClient`` port. It plays the IdP's part of the flow: it keeps
what the authorization request carried (state, nonce, PKCE challenge), issues one-time codes,
and at the token step enforces PKCE and puts the nonce into the "ID token" the way a real IdP
does. Tests can make it misbehave (wrong nonce, replayed code, IdP outage).
"""

from __future__ import annotations

import base64
import hashlib
import secrets
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, urlsplit

from app.modules.identity.schemas import IdpIdentity, OidcError


@dataclass
class _Pending:
    state: str
    nonce: str
    challenge: str
    redirect_uri: str


@dataclass
class FakeOidc:
    authorize_base: str = "https://idp.test/authorize"
    end_session: str | None = "https://idp.test/logout"
    nonce_override: str | None = None
    unavailable: bool = False
    pending: dict[str, _Pending] = field(default_factory=dict)
    codes: dict[str, tuple[_Pending, IdpIdentity]] = field(default_factory=dict)
    exchanged: list[str] = field(default_factory=list)

    # ---- the port
    def authorization_url(
        self, *, redirect_uri: str, state: str, nonce: str, code_challenge: str
    ) -> str:
        if self.unavailable:
            raise OidcError("discovery_unavailable")
        self.pending[state] = _Pending(state, nonce, code_challenge, redirect_uri)
        return (
            f"{self.authorize_base}?response_type=code&state={state}&nonce={nonce}"
            f"&code_challenge={code_challenge}&code_challenge_method=S256"
            f"&redirect_uri={redirect_uri}"
        )

    def complete(
        self, *, code: str, redirect_uri: str, code_verifier: str, nonce: str
    ) -> IdpIdentity:
        if code not in self.codes:
            raise OidcError("token_exchange_refused")
        pending, identity = self.codes.pop(code)  # one-time code
        self.exchanged.append(code)
        digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
        if base64.urlsafe_b64encode(digest).rstrip(b"=").decode() != pending.challenge:
            raise OidcError("token_exchange_refused")  # PKCE failed at the IdP
        if redirect_uri != pending.redirect_uri:
            raise OidcError("token_exchange_refused")
        token_nonce = self.nonce_override if self.nonce_override is not None else pending.nonce
        if token_nonce != nonce:
            raise OidcError("nonce_mismatch")
        return identity

    def end_session_url(self, *, post_logout_redirect_uri: str) -> str | None:
        if self.end_session is None:
            return None
        return f"{self.end_session}?post_logout_redirect_uri={post_logout_redirect_uri}"

    # ---- the IdP's side, for tests
    def approve(
        self, redirect_url: str, subject: str, claims: dict[str, Any] | None = None
    ) -> dict[str, str]:
        """The user signs in at the IdP: return the query the IdP sends to the callback."""
        query = parse_qs(urlsplit(redirect_url).query)
        state = query["state"][0]
        code = secrets.token_urlsafe(16)
        self.codes[code] = (
            self.pending[state],
            IdpIdentity(subject=subject, claims={"sub": subject, **(claims or {})}),
        )
        return {"code": code, "state": state}
