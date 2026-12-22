"""Contract test: the client against the JSON shapes Keycloak serves.

NOT a live test. The fixtures in ``fixtures/`` have the shape of Keycloak 26's discovery
document, token response and ID token claims (field names, value types, the extra fields a real
server adds), with synthetic values only. The signing key and the signature are made at test time.
This proves the client reads those shapes; it does not prove a running Keycloak behaves that way.
Run the flow against the dev compose service (docs/production/keycloak-dev.md) to close that gap.
"""

import json
from pathlib import Path

import httpx

from app.modules.identity.service.oidc import HttpOidcClient
from app.modules.identity.service.roles import RoleMapper, load_role_map
from tests.identity.fake_issuer import (
    CLIENT_ID,
    CLIENT_SECRET,
    ISSUER,
    FakeIssuer,
    load_fixture,
)

REDIRECT = "http://localhost:8000/api/v1/auth/callback"
NONCE = "contract-nonce"
REALM_EXPORT = (
    Path(__file__).resolve().parents[3] / "infra" / "keycloak" / "sentineltrace-dev-realm.json"
)


def test_discovery_fixture_has_the_fields_the_client_depends_on() -> None:
    discovery = load_fixture("keycloak_discovery.json")

    for name in ("issuer", "authorization_endpoint", "token_endpoint", "jwks_uri"):
        assert isinstance(discovery[name], str)
    assert "S256" in discovery["code_challenge_methods_supported"]
    assert "client_secret_basic" in discovery["token_endpoint_auth_methods_supported"]
    assert "code" in discovery["response_types_supported"]
    assert isinstance(discovery["end_session_endpoint"], str)


def test_keycloak_shaped_flow_end_to_end_with_role_mapping() -> None:
    issuer = FakeIssuer(
        discovery=load_fixture("keycloak_discovery.json"),
        token_response=load_fixture("keycloak_token_response.json"),
        claims_template=load_fixture("keycloak_id_token_claims.json"),
    )
    client = HttpOidcClient(
        issuer=ISSUER,
        client_id=CLIENT_ID,
        client_secret=lambda: CLIENT_SECRET,
        http=httpx.Client(
            transport=httpx.MockTransport(issuer.handler(lambda _r: issuer.id_token(NONCE)))
        ),
    )

    url = client.authorization_url(
        redirect_uri=REDIRECT, state="s", nonce=NONCE, code_challenge="c" * 43
    )
    identity = client.complete(
        code="code", redirect_uri=REDIRECT, code_verifier="v" * 43, nonce=NONCE
    )

    assert "/protocol/openid-connect/auth?" in url
    assert identity.claims["typ"] == "ID"
    assert identity.claims["azp"] == CLIENT_ID
    # Keycloak adds its default composite role to the claim; not in the map, so it grants nothing.
    mapper = RoleMapper(load_role_map(None), "roles")
    assert mapper.map(identity.claims) == [("compliance_officer", "officer")]


def test_the_dev_realm_export_matches_what_the_client_and_mapping_expect() -> None:
    realm = json.loads(REALM_EXPORT.read_text(encoding="utf-8"))

    assert realm["realm"] == "sentineltrace-dev"
    assert realm["sslRequired"] in ("none", "external")
    role_names = {role["name"] for role in realm["roles"]["realm"]}
    assert {"analyst", "officer", "admin", "auditor"} <= role_names
    client = next(c for c in realm["clients"] if c["clientId"] == CLIENT_ID)
    assert client["publicClient"] is False
    assert client["standardFlowEnabled"] is True
    assert client["implicitFlowEnabled"] is False
    assert client["directAccessGrantsEnabled"] is False
    assert client["attributes"]["pkce.code.challenge.method"] == "S256"
    assert all("*" not in uri for uri in client["redirectUris"])
    assert "http://localhost:8000/api/v1/auth/callback" in client["redirectUris"]
    mapper = next(m for m in client["protocolMappers"] if m["config"].get("claim.name") == "roles")
    assert mapper["config"]["id.token.claim"] == "true"
    # Every mapped role the app understands exists in the realm, and every user is synthetic.
    assert set(load_role_map(None)) <= role_names
    assert all(user["username"].startswith("dev-") for user in realm["users"])


def test_the_dev_realm_export_holds_no_real_secret() -> None:
    text = REALM_EXPORT.read_text(encoding="utf-8")
    realm = json.loads(text)
    client = next(c for c in realm["clients"] if c["clientId"] == CLIENT_ID)

    assert client["secret"] == "${KEYCLOAK_BFF_CLIENT_SECRET}"  # noqa: S105 (placeholder)
    for user in realm["users"]:
        value = user["credentials"][0]["value"]
        assert value.startswith("${")
        assert value.endswith("}")
