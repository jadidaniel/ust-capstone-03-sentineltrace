"""TECH_SPEC section 3 headers are present on every response, including errors."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.security_headers import SECURITY_HEADERS

EXPECTED = {
    "content-security-policy": "default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
    "strict-transport-security": "max-age=31536000; includeSubDomains",
    "x-content-type-options": "nosniff",
    "cache-control": "no-store",
    "referrer-policy": "no-referrer",
    "x-frame-options": "DENY",
}


def test_security_headers_constant_matches_spec() -> None:
    assert dict(SECURITY_HEADERS) == EXPECTED


def test_security_headers_present_on_healthz(client: TestClient) -> None:
    response = client.get("/healthz")

    for name, value in EXPECTED.items():
        assert response.headers.get(name) == value, name


def test_security_headers_present_on_problem_response(client: TestClient) -> None:
    response = client.get("/no-such-route")

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/problem+json")
    for name, value in EXPECTED.items():
        assert response.headers.get(name) == value, name


def test_route_cannot_weaken_security_headers(app: FastAPI) -> None:
    from fastapi.responses import PlainTextResponse

    weak_headers = {"Cache-Control": "public", "X-Frame-Options": "ALLOWALL"}

    @app.get("/_test/weak-headers")
    def weak() -> PlainTextResponse:
        return PlainTextResponse("ok", headers=weak_headers)

    with TestClient(app) as client:
        response = client.get("/_test/weak-headers")

    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-frame-options"] == "DENY"
