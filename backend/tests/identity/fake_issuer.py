"""A fake OIDC issuer behind an ``httpx.MockTransport``: discovery, JWKS and token endpoints.

It signs ID tokens with a throwaway RSA key made at test time. No network, no real credentials.
"""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

ISSUER = "http://localhost:8080/realms/sentineltrace-dev"
CLIENT_ID = "sentineltrace-bff"
CLIENT_SECRET = "synthetic-client-secret"  # noqa: S105 (test double, not a credential)
KID = "synthetic-key-1"


def _b64int(value: int) -> str:
    raw = value.to_bytes((value.bit_length() + 7) // 8, "big")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def new_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def jwk_for(key: rsa.RSAPrivateKey, kid: str = KID) -> dict[str, Any]:
    numbers = key.public_key().public_numbers()
    return {
        "kid": kid,
        "kty": "RSA",
        "alg": "RS256",
        "use": "sig",
        "n": _b64int(numbers.n),
        "e": _b64int(numbers.e),
        "x5c": ["c3ludGhldGljLWNlcnRpZmljYXRl"],
        "x5t": "synthetic",
        "x5t#S256": "synthetic",
    }


@dataclass
class FakeIssuer:
    discovery: dict[str, Any]
    key: rsa.RSAPrivateKey = field(default_factory=new_key)
    token_response: dict[str, Any] = field(default_factory=dict)
    claims_template: dict[str, Any] = field(default_factory=dict)
    token_status: int = 200
    requests: list[httpx.Request] = field(default_factory=list)
    jwks_keys: list[dict[str, Any]] | None = None
    jwks_calls: int = 0

    def id_token(
        self,
        nonce: str,
        *,
        key: Any = None,
        algorithm: str = "RS256",
        kid: str | None = KID,
        **overrides: Any,
    ) -> str:
        now = int(time.time())
        claims = {
            **self.claims_template,
            "exp": now + 300,
            "iat": now,
            "auth_time": now,
            "nonce": nonce,
            **overrides,
        }
        claims = {k: v for k, v in claims.items() if v is not None}
        headers = {"kid": kid} if kid else {}
        return jwt.encode(claims, key or self.key, algorithm=algorithm, headers=headers)

    def handler(self, build_token: Callable[[httpx.Request], str]) -> Callable[..., httpx.Response]:
        def handle(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            url = str(request.url)
            if url == self.discovery["issuer"] + "/.well-known/openid-configuration":
                return httpx.Response(200, json=self.discovery)
            if url == self.discovery["jwks_uri"]:
                self.jwks_calls += 1
                return httpx.Response(200, json={"keys": self.jwks_keys or [jwk_for(self.key)]})
            if url == self.discovery["token_endpoint"] and request.method == "POST":
                if self.token_status != 200:
                    return httpx.Response(self.token_status, json={"error": "invalid_grant"})
                body = {**self.token_response, "id_token": build_token(request)}
                return httpx.Response(200, json=body)
            return httpx.Response(404)

        return handle


def form(request: httpx.Request) -> dict[str, str]:
    from urllib.parse import parse_qsl

    return dict(parse_qsl(request.content.decode()))


def load_fixture(name: str) -> Any:
    from pathlib import Path

    return json.loads((Path(__file__).parent / "fixtures" / name).read_text(encoding="utf-8"))
