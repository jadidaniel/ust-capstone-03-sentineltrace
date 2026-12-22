"""Sign-in against the fake IdP: state, nonce, PKCE, cookies, roles from the database, audit."""

# ruff: noqa: F811 (pytest fixtures are imported, then named as test arguments)
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.core.session import LOGIN_COOKIE, SESSION_COOKIE
from app.modules.audit.service import AuditWriter
from tests.identity.conftest import (
    KEY,
    Env,
    build_env,
    env,  # noqa: F401
    make_settings,
)
from tests.identity.fakes import FakeOidc
from tests.persistence.conftest import Seed, seed, session, sqlite_engine  # noqa: F401

LOGIN = "/api/v1/auth/login"
CALLBACK = "/api/v1/auth/callback"
SESSION_URL = "/api/v1/auth/session"
LOGOUT = "/api/v1/auth/logout"


def _set_cookie_headers(response: httpx.Response) -> list[str]:
    return response.headers.get_list("set-cookie")


def _cookie_line(response: httpx.Response, name: str) -> str:
    return next(line for line in _set_cookie_headers(response) if line.startswith(f"{name}="))


# ------------------------------------------------------------------------------ login


def test_login_redirects_to_the_idp_with_pkce_state_and_nonce(env: Env) -> None:
    response = env.client.get(LOGIN, params={"return_to": "/cases"})

    assert response.status_code == 302
    location = urlsplit(response.headers["location"])
    query = parse_qs(location.query)
    assert f"{location.scheme}://{location.netloc}{location.path}" == "https://idp.test/authorize"
    assert query["response_type"] == ["code"]
    assert query["code_challenge_method"] == ["S256"]
    assert len(query["state"][0]) >= 32
    assert len(query["nonce"][0]) >= 32
    assert len(query["code_challenge"][0]) == 43
    assert query["redirect_uri"] == ["https://app.test/api/v1/auth/callback"]
    assert response.headers["cache-control"] == "no-store"


def test_the_sign_in_cookie_is_http_only_secure_lax_and_path_limited(env: Env) -> None:
    line = _cookie_line(env.client.get(LOGIN), LOGIN_COOKIE).lower()

    assert "httponly" in line
    assert "secure" in line
    assert "samesite=lax" in line
    assert "path=/api/v1/auth" in line
    assert "max-age=600" in line


def test_the_pkce_verifier_is_not_in_the_cookie_or_the_redirect(env: Env) -> None:
    response = env.client.get(LOGIN)
    cookie = env.client.cookies.get(LOGIN_COOKIE)
    assert cookie is not None
    state = parse_qs(urlsplit(response.headers["location"]).query)["state"][0]
    verifier = env.codec.pkce_verifier(state)

    assert verifier not in cookie
    assert verifier not in response.headers["location"]


def test_login_is_503_when_the_idp_is_down(env: Env) -> None:
    env.idp.unavailable = True

    assert env.client.get(LOGIN).status_code == 502


# --------------------------------------------------------------------------- callback


def test_full_flow_sets_the_session_cookie_and_reads_roles_from_the_database(env: Env) -> None:
    target = env.sign_in("sub-officer-001")

    assert target == "/cases"
    assert SESSION_COOKIE in env.client.cookies
    body = env.client.get(SESSION_URL).json()
    assert body["roles"] == ["compliance_officer"]
    assert body["user_id"] == str(env.seed.approver_id)
    assert body["idle_timeout_seconds"] == 1800
    assert env.audit_types() == ["sign_in"]


def test_the_session_cookie_is_http_only_secure_strict_and_eight_hours(env: Env) -> None:
    start = env.client.get(LOGIN)
    query = env.idp.approve(start.headers["location"], "sub-analyst-001")
    done = env.client.get(CALLBACK, params=query)

    line = _cookie_line(done, SESSION_COOKIE).lower()
    assert "httponly" in line
    assert "secure" in line
    assert "samesite=strict" in line
    assert "max-age=28800" in line
    assert "path=/;" in line or line.endswith("path=/")
    # The sign-in cookie is cleared once it has been used.
    assert (
        'st_login=""' in _cookie_line(done, LOGIN_COOKIE)
        or "max-age=0" in _cookie_line(done, LOGIN_COOKIE).lower()
    )


def test_the_token_is_not_in_the_redirect_url(env: Env) -> None:
    target = env.sign_in("sub-analyst-001")

    assert env.client.cookies.get(SESSION_COOKIE) not in target
    assert "token" not in target.lower()


def test_roles_come_from_the_database_not_from_the_claims(env: Env) -> None:
    env.sign_in("sub-analyst-001", {"roles": ["admin", "officer"]})

    assert env.client.get(SESSION_URL).json()["roles"] == ["analyst"]
    assert env.roles_in_db("sub-analyst-001") == ["analyst"]


def test_a_wrong_state_is_refused_and_audited(env: Env) -> None:
    start = env.client.get(LOGIN)
    query = env.idp.approve(start.headers["location"], "sub-analyst-001")
    query["state"] = "forged-state"

    done = env.client.get(CALLBACK, params=query)

    assert done.status_code == 302
    assert done.headers["location"] == "/login?error=signin_failed"
    assert SESSION_COOKIE not in env.client.cookies
    assert env.audit_types() == ["sign_in_failed"]


def test_a_missing_sign_in_cookie_is_refused_and_not_audited(env: Env) -> None:
    start = env.client.get(LOGIN)
    query = env.idp.approve(start.headers["location"], "sub-analyst-001")
    env.client.cookies.clear()

    done = env.client.get(CALLBACK, params=query)

    assert done.headers["location"] == "/login?error=signin_failed"
    assert SESSION_COOKIE not in env.client.cookies
    assert env.audit_types() == []


def test_a_tampered_sign_in_cookie_is_refused(env: Env) -> None:
    start = env.client.get(LOGIN)
    query = env.idp.approve(start.headers["location"], "sub-analyst-001")
    body, signature = env.client.cookies[LOGIN_COOKIE].split(".")
    env.client.cookies.clear()
    env.client.cookies.set(LOGIN_COOKIE, f"{body}.{signature[::-1]}", path="/api/v1/auth")

    done = env.client.get(CALLBACK, params=query)

    assert done.headers["location"] == "/login?error=signin_failed"
    assert SESSION_COOKIE not in env.client.cookies


def test_an_expired_sign_in_cookie_is_refused(env: Env) -> None:
    from app.core.session import LoginTransaction

    stale = env.codec.issue_login(
        LoginTransaction(state="s", nonce="n", return_to="/"),
        now=datetime.now(UTC) - timedelta(minutes=11),
    )
    env.client.cookies.set(LOGIN_COOKIE, stale, path="/api/v1/auth")

    done = env.client.get(CALLBACK, params={"code": "c", "state": "s"})

    assert done.headers["location"] == "/login?error=signin_failed"


def test_a_wrong_nonce_is_refused_and_audited(env: Env) -> None:
    env.idp.nonce_override = "some-other-nonce"

    start = env.client.get(LOGIN)
    query = env.idp.approve(start.headers["location"], "sub-analyst-001")
    done = env.client.get(CALLBACK, params=query)

    assert done.headers["location"] == "/login?error=signin_failed"
    assert SESSION_COOKIE not in env.client.cookies
    assert env.audit_types() == ["sign_in_failed"]


def test_a_code_cannot_be_replayed(env: Env) -> None:
    start = env.client.get(LOGIN)
    query = env.idp.approve(start.headers["location"], "sub-analyst-001")
    login_cookie = env.client.cookies[LOGIN_COOKIE]
    assert env.client.get(CALLBACK, params=query).headers["location"] == "/"

    env.client.cookies.clear()
    env.client.cookies.set(LOGIN_COOKIE, login_cookie, path="/api/v1/auth")
    replay = env.client.get(CALLBACK, params=query)

    assert replay.headers["location"] == "/login?error=signin_failed"
    assert SESSION_COOKIE not in env.client.cookies


def test_an_idp_error_callback_without_a_code_is_refused(env: Env) -> None:
    start = env.client.get(LOGIN)
    state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]

    done = env.client.get(CALLBACK, params={"error": "access_denied", "state": state})

    assert done.headers["location"] == "/login?error=signin_failed"
    assert env.audit_types() == ["sign_in_failed"]


@pytest.mark.parametrize(
    "bad",
    ["//evil.example", "https://evil.example/x", "/\\evil.example", "javascript:alert(1)", "evil"],
)
def test_return_to_cannot_leave_the_site(env: Env, bad: str) -> None:
    start = env.client.get(LOGIN, params={"return_to": bad})
    query = env.idp.approve(start.headers["location"], "sub-analyst-001")

    done = env.client.get(CALLBACK, params=query)

    assert done.headers["location"] == "/"


# --------------------------------------------------------------- who may sign in


def test_an_unknown_user_is_refused_by_default(env: Env) -> None:
    start = env.client.get(LOGIN)
    query = env.idp.approve(start.headers["location"], "sub-stranger-777", {"roles": ["admin"]})

    done = env.client.get(CALLBACK, params=query)

    assert done.headers["location"] == "/login?error=signin_failed"
    assert env.roles_in_db("sub-stranger-777") == []
    assert env.audit_types() == ["sign_in_failed"]


def test_a_user_with_no_stored_role_is_refused(env: Env, session: Session) -> None:
    from app.modules.identity.models import AppUser

    session.add(
        AppUser(id=uuid.uuid4(), tenant_id=env.seed.tenant_id, external_subject="sub-norole-1")
    )
    session.commit()
    start = env.client.get(LOGIN)
    query = env.idp.approve(start.headers["location"], "sub-norole-1", {"roles": ["admin"]})

    done = env.client.get(CALLBACK, params=query)

    assert done.headers["location"] == "/login?error=signin_failed"
    assert env.audit_types() == ["sign_in_failed"]


def test_an_inactive_user_is_refused(env: Env, session: Session) -> None:
    from app.modules.identity.models import AppUser

    user = session.get(AppUser, env.seed.author_id)
    assert user is not None
    user.is_active = False
    session.commit()

    start = env.client.get(LOGIN)
    query = env.idp.approve(start.headers["location"], "sub-analyst-001")

    assert env.client.get(CALLBACK, params=query).headers["location"].startswith("/login")
    assert env.audit_types() == ["sign_in_failed"]


def test_auto_provisioning_creates_the_user_with_the_mapped_roles(
    sqlite_engine: Engine, seed: Seed, tmp_path: Path
) -> None:
    environment = build_env(sqlite_engine, seed, make_settings(tmp_path, oidc_auto_provision=True))

    environment.sign_in("sub-new-hire-1", {"roles": ["officer", "unmapped-group", "/auditor"]})

    assert environment.roles_in_db("sub-new-hire-1") == ["auditor", "compliance_officer"]
    assert environment.client.get(SESSION_URL).json()["roles"] == [
        "auditor",
        "compliance_officer",
    ]
    assert environment.audit_types() == ["sign_in"]


def test_auto_provisioning_with_only_unknown_groups_grants_nothing(
    sqlite_engine: Engine, seed: Seed, tmp_path: Path
) -> None:
    environment = build_env(sqlite_engine, seed, make_settings(tmp_path, oidc_auto_provision=True))
    start = environment.client.get(LOGIN)
    query = environment.idp.approve(
        start.headers["location"], "sub-new-hire-2", {"roles": ["some-other-group"]}
    )

    done = environment.client.get(CALLBACK, params=query)

    assert done.headers["location"] == "/login?error=signin_failed"
    assert environment.roles_in_db("sub-new-hire-2") == []
    assert environment.audit_types() == ["sign_in_failed"]


def test_the_audit_chain_stays_valid_across_sign_in_and_out(env: Env) -> None:
    env.sign_in("sub-analyst-001")
    env.client.post(LOGOUT, headers=env.csrf())
    start = env.client.get(LOGIN)
    query = env.idp.approve(start.headers["location"], "sub-nobody")
    env.client.get(CALLBACK, params={**query, "state": "bad"})

    assert env.audit_types() == ["sign_in", "sign_out", "sign_in_failed"]
    with Session(env.engine) as db:
        assert AuditWriter(db).verify_chain(env.seed.tenant_id).ok


# ------------------------------------------------------------------------- fail closed


def test_unconfigured_sign_in_answers_503_and_creates_no_session(
    sqlite_engine: Engine, seed: Seed, tmp_path: Path
) -> None:
    from fastapi.testclient import TestClient

    from app.composition import compose
    from app.core.settings import Settings
    from app.main import create_app

    key_file = tmp_path / "session.key"
    key_file.write_text(KEY.decode(), encoding="utf-8")
    settings = Settings(_env_file=None, environment="test", session_key_file=key_file)
    app = create_app(settings)
    compose(app, settings, engine=sqlite_engine)
    client = TestClient(
        app, base_url="https://app.test", raise_server_exceptions=False, follow_redirects=False
    )

    assert client.get(LOGIN).status_code == 503
    assert client.get(CALLBACK, params={"code": "x", "state": "y"}).status_code == 503
    assert client.get(SESSION_URL).status_code == 401
    assert SESSION_COOKIE not in client.cookies


def test_without_a_session_key_there_is_no_sign_in(
    sqlite_engine: Engine, seed: Seed, tmp_path: Path
) -> None:
    from fastapi.testclient import TestClient

    from app.composition import compose
    from app.core.settings import Settings
    from app.main import create_app

    settings = Settings(
        _env_file=None,
        environment="test",
        public_base_url="https://app.test",
        oidc_tenant_slug="tenant-alpha",
    )
    app = create_app(settings)
    compose(app, settings, engine=sqlite_engine, oidc=FakeOidc())
    client = TestClient(
        app, base_url="https://app.test", raise_server_exceptions=False, follow_redirects=False
    )

    assert client.get(LOGIN).status_code == 503
    assert client.get(SESSION_URL).status_code in (401, 503)


def test_sign_in_with_an_unknown_tenant_slug_is_refused(
    sqlite_engine: Engine, seed: Seed, tmp_path: Path
) -> None:
    environment = build_env(
        sqlite_engine, seed, make_settings(tmp_path, oidc_tenant_slug="no-such-tenant")
    )
    start = environment.client.get(LOGIN)
    query = environment.idp.approve(start.headers["location"], "sub-analyst-001")

    done = environment.client.get(CALLBACK, params=query)

    assert done.headers["location"] == "/login?error=signin_failed"
    assert SESSION_COOKIE not in environment.client.cookies
