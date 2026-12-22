"""OIDC client for the BFF: authorization code with PKCE (S256), as a confidential client.

``HttpOidcClient`` works against any OIDC provider that publishes a discovery document; the dev
provider is Keycloak (``docs/production/keycloak-dev.md``). It takes an ``httpx.Client`` so tests
run it against a mock transport and never touch the network.

What it checks on the ID token: signature (RS, PS or ES algorithms from the provider's JWKS; never
``none`` or an HMAC algorithm), issuer, audience (the client ID), ``azp`` when the audience has
several values, expiry, issued-at, a subject, and the nonce. Failures raise ``OidcError`` with a
fixed reason code. Nothing here logs or returns a code, a token or the client secret; the access
and refresh tokens from the token response are not read and not kept.
"""

from __future__ import annotations

import hmac
import threading
from collections.abc import Callable
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt

from app.modules.identity.schemas import IdpIdentity, OidcError

_ALLOWED_ALGORITHMS = ("RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384")
_CLOCK_LEEWAY_S = 30
_REQUIRED_ENDPOINTS = ("issuer", "authorization_endpoint", "token_endpoint", "jwks_uri")


class HttpOidcClient:
    def __init__(
        self,
        *,
        issuer: str,
        client_id: str,
        client_secret: Callable[[], str],
        http: httpx.Client,
        discovery_url: str | None = None,
        scope: str = "openid",
    ) -> None:
        self._issuer = issuer.rstrip("/")
        self._client_id = client_id
        self._client_secret = client_secret
        self._http = http
        self._discovery_url = discovery_url or f"{self._issuer}/.well-known/openid-configuration"
        self._scope = scope
        self._lock = threading.Lock()
        self._discovered: dict[str, Any] | None = None
        self._keys: dict[str | None, Any] = {}

    # ------------------------------------------------------------------------ discovery

    def _get_json(self, url: str, reason: str) -> dict[str, Any]:
        try:
            response = self._http.get(url, headers={"Accept": "application/json"})
            response.raise_for_status()
            body = response.json()
        except (httpx.HTTPError, ValueError):
            raise OidcError(reason) from None
        if not isinstance(body, dict):
            raise OidcError(reason)
        return body

    def _discovery(self) -> dict[str, Any]:
        with self._lock:
            if self._discovered is not None:
                return self._discovered
        doc = self._get_json(self._discovery_url, "discovery_unavailable")
        if any(not isinstance(doc.get(name), str) or not doc[name] for name in _REQUIRED_ENDPOINTS):
            raise OidcError("discovery_incomplete")
        if str(doc["issuer"]).rstrip("/") != self._issuer:
            raise OidcError("issuer_mismatch")
        methods = doc.get("code_challenge_methods_supported")
        if isinstance(methods, list) and "S256" not in methods:
            raise OidcError("pkce_s256_unsupported")
        with self._lock:
            self._discovered = doc
        return doc

    # ---------------------------------------------------------------------- login steps

    def authorization_url(
        self, *, redirect_uri: str, state: str, nonce: str, code_challenge: str
    ) -> str:
        endpoint = self._discovery()["authorization_endpoint"]
        query = urlencode(
            {
                "response_type": "code",
                "client_id": self._client_id,
                "redirect_uri": redirect_uri,
                "scope": self._scope,
                "state": state,
                "nonce": nonce,
                "code_challenge": code_challenge,
                "code_challenge_method": "S256",
            }
        )
        separator = "&" if "?" in endpoint else "?"
        return f"{endpoint}{separator}{query}"

    def complete(
        self, *, code: str, redirect_uri: str, code_verifier: str, nonce: str
    ) -> IdpIdentity:
        discovery = self._discovery()
        try:
            response = self._http.post(
                discovery["token_endpoint"],
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": redirect_uri,
                    "code_verifier": code_verifier,
                    "client_id": self._client_id,
                },
                auth=httpx.BasicAuth(self._client_id, self._client_secret()),
                headers={"Accept": "application/json"},
            )
        except httpx.HTTPError:
            raise OidcError("token_endpoint_unreachable") from None
        if response.status_code != 200:
            raise OidcError("token_exchange_refused")
        try:
            body = response.json()
        except ValueError:
            raise OidcError("token_response_invalid") from None
        id_token = body.get("id_token") if isinstance(body, dict) else None
        if not isinstance(id_token, str) or not id_token:
            raise OidcError("id_token_missing")
        if isinstance(body, dict) and str(body.get("token_type", "")).lower() != "bearer":
            raise OidcError("token_type_unexpected")
        claims = self._verify_id_token(id_token, discovery["jwks_uri"])
        token_nonce = claims.get("nonce")
        if not isinstance(token_nonce, str) or not hmac.compare_digest(
            token_nonce.encode("utf-8"), nonce.encode("utf-8")
        ):
            raise OidcError("nonce_mismatch")
        return IdpIdentity(subject=str(claims["sub"]), claims=claims)

    def end_session_url(self, *, post_logout_redirect_uri: str) -> str | None:
        endpoint = self._discovery().get("end_session_endpoint")
        if not isinstance(endpoint, str) or not endpoint:
            return None
        query = urlencode(
            {"client_id": self._client_id, "post_logout_redirect_uri": post_logout_redirect_uri}
        )
        separator = "&" if "?" in endpoint else "?"
        return f"{endpoint}{separator}{query}"

    # ------------------------------------------------------------------ ID token check

    def _signing_key(self, kid: str | None, jwks_uri: str) -> Any:  # noqa: ANN401
        if kid in self._keys:
            return self._keys[kid]
        document = self._get_json(jwks_uri, "jwks_unavailable")
        keys = document.get("keys")
        if not isinstance(keys, list):
            raise OidcError("jwks_invalid")
        fresh: dict[str | None, Any] = {}
        for entry in keys:
            if not isinstance(entry, dict) or entry.get("use", "sig") != "sig":
                continue
            try:
                fresh[entry.get("kid")] = jwt.PyJWK.from_dict(entry).key
            except (jwt.PyJWTError, ValueError, TypeError):
                continue
        self._keys = fresh
        if kid not in fresh:
            raise OidcError("signing_key_unknown")
        return fresh[kid]

    def _verify_id_token(self, token: str, jwks_uri: str) -> dict[str, Any]:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError:
            raise OidcError("id_token_malformed") from None
        algorithm = header.get("alg")
        if algorithm not in _ALLOWED_ALGORITHMS:
            raise OidcError("id_token_algorithm")
        kid = header.get("kid")
        key = self._signing_key(kid if isinstance(kid, str) else None, jwks_uri)
        try:
            claims: dict[str, Any] = jwt.decode(
                token,
                key,
                algorithms=[algorithm],
                audience=self._client_id,
                issuer=self._issuer,
                leeway=_CLOCK_LEEWAY_S,
                options={"require": ["exp", "iat", "iss", "aud", "sub"]},
            )
        except jwt.ExpiredSignatureError:
            raise OidcError("id_token_expired") from None
        except jwt.InvalidAudienceError:
            raise OidcError("id_token_audience") from None
        except jwt.InvalidIssuerError:
            raise OidcError("id_token_issuer") from None
        except jwt.PyJWTError:
            raise OidcError("id_token_invalid") from None
        audience = claims.get("aud")
        if (
            isinstance(audience, list)
            and len(audience) > 1
            and claims.get("azp") != self._client_id
        ):
            raise OidcError("id_token_azp")
        if not isinstance(claims.get("sub"), str) or not claims["sub"]:
            raise OidcError("id_token_subject")
        return claims
