"""HttpOidcClient against a fake issuer over a mock transport: ID token and exchange checks."""

import base64
import hashlib
import json
from typing import Any

import httpx
import jwt
import pytest

from app.modules.identity.schemas import OidcError
from app.modules.identity.service.oidc import HttpOidcClient
from tests.identity.fake_issuer import (
    CLIENT_ID,
    CLIENT_SECRET,
    ISSUER,
    FakeIssuer,
    form,
    jwk_for,
    load_fixture,
    new_key,
)

REDIRECT = "https://app.test/api/v1/auth/callback"
NONCE = "n" * 43
VERIFIER = "v" * 43


def _setup(**issuer_kwargs: Any) -> tuple[HttpOidcClient, FakeIssuer]:
    discovery = load_fixture("keycloak_discovery.json")
    issuer = FakeIssuer(
        discovery=discovery,
        token_response=load_fixture("keycloak_token_response.json"),
        claims_template=load_fixture("keycloak_id_token_claims.json"),
        **issuer_kwargs,
    )

    def build(_request: httpx.Request) -> str:
        return issuer.id_token(NONCE)

    http = httpx.Client(transport=httpx.MockTransport(issuer.handler(build)))
    client = HttpOidcClient(
        issuer=ISSUER, client_id=CLIENT_ID, client_secret=lambda: CLIENT_SECRET, http=http
    )
    return client, issuer


def _client_with(issuer: FakeIssuer, build: Any) -> HttpOidcClient:
    http = httpx.Client(transport=httpx.MockTransport(issuer.handler(build)))
    return HttpOidcClient(
        issuer=ISSUER, client_id=CLIENT_ID, client_secret=lambda: CLIENT_SECRET, http=http
    )


def _complete(client: HttpOidcClient) -> Any:
    return client.complete(code="c0de", redirect_uri=REDIRECT, code_verifier=VERIFIER, nonce=NONCE)


def test_a_valid_exchange_returns_the_verified_identity() -> None:
    client, issuer = _setup()

    identity = _complete(client)

    assert identity.subject == "00000000-0000-4000-8000-0000000000a1"
    assert identity.claims["roles"] == ["officer", "default-roles-sentineltrace-dev"]
    sent = next(r for r in issuer.requests if r.method == "POST")
    body = form(sent)
    assert body["grant_type"] == "authorization_code"
    assert body["code_verifier"] == VERIFIER
    assert body["redirect_uri"] == REDIRECT
    assert body["code"] == "c0de"


def test_the_client_secret_goes_in_the_basic_header_not_the_body_or_url() -> None:
    client, issuer = _setup()
    _complete(client)
    sent = next(r for r in issuer.requests if r.method == "POST")

    expected = base64.b64encode(f"{CLIENT_ID}:{CLIENT_SECRET}".encode()).decode()
    assert sent.headers["authorization"] == f"Basic {expected}"
    assert CLIENT_SECRET not in sent.content.decode()
    assert CLIENT_SECRET not in str(sent.url)


def test_authorization_url_carries_pkce_s256_state_nonce_and_the_client() -> None:
    client, _ = _setup()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).rstrip(b"=")

    url = client.authorization_url(
        redirect_uri=REDIRECT, state="st", nonce=NONCE, code_challenge=challenge.decode()
    )

    assert url.startswith(
        "http://localhost:8080/realms/sentineltrace-dev/protocol/openid-connect/auth?"
    )
    for part in (
        "response_type=code",
        "client_id=sentineltrace-bff",
        "code_challenge_method=S256",
        "scope=openid",
        "state=st",
        f"nonce={NONCE}",
    ):
        assert part in url
    assert CLIENT_SECRET not in url


def test_a_wrong_nonce_is_refused() -> None:
    client, issuer = _setup()
    client = _client_with(issuer, lambda _r: issuer.id_token("a-different-nonce"))

    with pytest.raises(OidcError) as info:
        _complete(client)

    assert info.value.reason == "nonce_mismatch"


def test_a_missing_nonce_is_refused() -> None:
    _, issuer = _setup()
    client = _client_with(issuer, lambda _r: issuer.id_token(None))  # type: ignore[arg-type]

    with pytest.raises(OidcError, match="nonce_mismatch"):
        _complete(client)


@pytest.mark.parametrize(
    ("override", "reason"),
    [
        ({"aud": "some-other-client", "azp": "some-other-client"}, "id_token_audience"),
        ({"iss": "http://evil.example/realms/x"}, "id_token_issuer"),
        ({"exp": 1_000}, "id_token_expired"),
        ({"sub": None}, "id_token_invalid"),
        ({"aud": [CLIENT_ID, "account"], "azp": "account"}, "id_token_azp"),
    ],
)
def test_bad_id_token_claims_are_refused(override: dict[str, Any], reason: str) -> None:
    _, issuer = _setup()
    client = _client_with(issuer, lambda _r: issuer.id_token(NONCE, **override))

    with pytest.raises(OidcError) as info:
        _complete(client)

    assert info.value.reason == reason


def test_a_token_signed_by_another_key_is_refused() -> None:
    _, issuer = _setup()
    client = _client_with(issuer, lambda _r: issuer.id_token(NONCE, key=new_key()))

    with pytest.raises(OidcError) as info:
        _complete(client)

    assert info.value.reason == "id_token_invalid"


def test_an_unsigned_token_is_refused() -> None:
    _, issuer = _setup()
    header = base64.urlsafe_b64encode(json.dumps({"alg": "none", "kid": "x"}).encode()).rstrip(b"=")
    claims = base64.urlsafe_b64encode(json.dumps({"sub": "x", "nonce": NONCE}).encode()).rstrip(
        b"="
    )
    client = _client_with(issuer, lambda _r: f"{header.decode()}.{claims.decode()}.")

    with pytest.raises(OidcError) as info:
        _complete(client)

    assert info.value.reason == "id_token_algorithm"


def test_an_hmac_token_signed_with_the_public_key_is_refused() -> None:
    """The algorithm-confusion attack: HS256 with the published key as the secret."""
    _, issuer = _setup()
    public_n = jwk_for(issuer.key)["n"]
    forged = jwt.encode(
        {**issuer.claims_template, "exp": 9_999_999_999, "iat": 1, "nonce": NONCE},
        public_n * 3,
        algorithm="HS256",
        headers={"kid": "synthetic-key-1"},
    )
    client = _client_with(issuer, lambda _r: forged)

    with pytest.raises(OidcError) as info:
        _complete(client)

    assert info.value.reason == "id_token_algorithm"


def test_an_unknown_key_id_is_refused_after_one_jwks_refresh() -> None:
    _, issuer = _setup()
    client = _client_with(issuer, lambda _r: issuer.id_token(NONCE, kid="rotated-away"))

    with pytest.raises(OidcError) as info:
        _complete(client)

    assert info.value.reason == "signing_key_unknown"
    assert issuer.jwks_calls == 1


def test_a_rotated_key_is_picked_up_from_a_fresh_jwks() -> None:
    _, issuer = _setup()
    first = _client_with(issuer, lambda _r: issuer.id_token(NONCE))
    _complete(first)
    new = new_key()
    issuer.key = new
    issuer.jwks_keys = [jwk_for(new, "synthetic-key-2")]
    rotated = _client_with(issuer, lambda _r: issuer.id_token(NONCE, kid="synthetic-key-2"))

    assert _complete(rotated).subject


def test_the_token_endpoint_refusing_the_code_is_an_error_without_detail() -> None:
    _, issuer = _setup(token_status=400)
    client = _client_with(issuer, lambda _r: "unused")

    with pytest.raises(OidcError) as info:
        _complete(client)

    assert info.value.reason == "token_exchange_refused"
    assert "invalid_grant" not in str(info.value)


def test_a_discovery_document_for_another_issuer_is_refused() -> None:
    discovery = load_fixture("keycloak_discovery.json")
    discovery["issuer"] = "http://evil.example/realms/sentineltrace-dev"
    issuer = FakeIssuer(discovery=discovery)
    http = httpx.Client(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json=discovery))
    )
    client = HttpOidcClient(
        issuer=ISSUER, client_id=CLIENT_ID, client_secret=lambda: CLIENT_SECRET, http=http
    )
    del issuer

    with pytest.raises(OidcError, match="issuer_mismatch"):
        client.authorization_url(redirect_uri=REDIRECT, state="s", nonce="n", code_challenge="c")


def test_a_provider_without_s256_is_refused() -> None:
    discovery = load_fixture("keycloak_discovery.json")
    discovery["code_challenge_methods_supported"] = ["plain"]
    http = httpx.Client(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json=discovery))
    )
    client = HttpOidcClient(
        issuer=ISSUER, client_id=CLIENT_ID, client_secret=lambda: CLIENT_SECRET, http=http
    )

    with pytest.raises(OidcError, match="pkce_s256_unsupported"):
        client.authorization_url(redirect_uri=REDIRECT, state="s", nonce="n", code_challenge="c")


def test_an_unreachable_idp_is_an_error_not_a_crash() -> None:
    def down(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")

    client = HttpOidcClient(
        issuer=ISSUER,
        client_id=CLIENT_ID,
        client_secret=lambda: CLIENT_SECRET,
        http=httpx.Client(transport=httpx.MockTransport(down)),
    )

    with pytest.raises(OidcError, match="discovery_unavailable"):
        client.authorization_url(redirect_uri=REDIRECT, state="s", nonce="n", code_challenge="c")


def test_the_end_session_url_names_the_client_and_the_return_page() -> None:
    client, _ = _setup()

    url = client.end_session_url(post_logout_redirect_uri="https://app.test/login")

    assert url is not None
    assert url.startswith(
        "http://localhost:8080/realms/sentineltrace-dev/protocol/openid-connect/logout?"
    )
    assert "client_id=sentineltrace-bff" in url
    assert "post_logout_redirect_uri=https%3A%2F%2Fapp.test%2Flogin" in url
