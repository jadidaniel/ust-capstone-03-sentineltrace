"""Liveness and readiness probes are public and return no data."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.settings import Settings
from app.main import create_app


def test_healthz_returns_ok_without_token(client: TestClient) -> None:
    response = client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readyz_returns_ok_when_settings_loaded_without_token(client: TestClient) -> None:
    response = client.get("/readyz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_probes_do_not_require_authorization_header(app: FastAPI) -> None:
    with TestClient(app) as client:
        assert "authorization" not in {k.lower() for k in client.headers}
        assert client.get("/healthz").status_code == 200
        assert client.get("/readyz").status_code == 200


def test_readyz_reports_unavailable_when_settings_missing() -> None:
    app = create_app(Settings(_env_file=None, environment="test"))
    app.state.settings = None

    with TestClient(app) as client:
        response = client.get("/readyz")

    assert response.status_code == 503
    assert response.json() == {"status": "unavailable"}


def test_no_business_routes_are_registered(app: FastAPI) -> None:
    paths = {getattr(route, "path", "") for route in app.routes}

    assert paths >= {"/healthz", "/readyz"}
    business = [p for p in paths if p.startswith("/api/v1/") and not p.endswith("openapi.json")]
    assert business == []
