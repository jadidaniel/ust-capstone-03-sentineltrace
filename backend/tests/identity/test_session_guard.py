"""CSRF, idle timeout, absolute expiry, renewal, logout, forced sign-out (FR-SEC-06, FR-SEC-07)."""

# ruff: noqa: F811 (pytest fixtures are imported, then named as test arguments)
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.core.session import SESSION_COOKIE, SessionCodec
from app.modules.identity.models import RoleAssignment
from tests.identity.conftest import KEY, Env, env  # noqa: F401
from tests.persistence.conftest import Seed, seed, session, sqlite_engine  # noqa: F401

SESSION_URL = "/api/v1/auth/session"
LOGOUT = "/api/v1/auth/logout"
# A state-changing route of another module. Once the guard lets a request through, the route
# answers for itself (here 403 "access denied", the case does not exist); the guard's own
# refusal is a 403 problem document whose type names "csrf".
WRITE_URL = f"/api/v1/cases/{uuid.UUID(int=1)}/sar-drafts"


def _cookie_for(env: Env, subject: str, *, ago: timedelta) -> None:
    token = env.codec.issue(subject, env.seed.tenant_id, now=datetime.now(UTC) - ago)
    env.client.cookies.set(SESSION_COOKIE, token, domain="app.test", path="/")


# ----------------------------------------------------------------------------- CSRF


def test_a_state_changing_request_without_the_csrf_header_is_refused(env: Env) -> None:
    env.sign_in("sub-analyst-001")

    assert env.client.post(WRITE_URL).status_code == 403


def test_a_wrong_csrf_header_is_refused(env: Env) -> None:
    env.sign_in("sub-analyst-001")

    response = env.client.post(WRITE_URL, headers={"X-CSRF-Token": "not-the-token"})

    assert response.status_code == 403
    assert response.json()["type"].endswith("/csrf")


def test_the_csrf_token_of_another_session_is_refused(env: Env) -> None:
    env.sign_in("sub-officer-001")
    officer_token = env.csrf()
    env.client.cookies.clear()
    env.sign_in("sub-analyst-001")

    assert env.client.post(WRITE_URL, headers=officer_token).status_code == 403


def test_the_right_csrf_header_reaches_the_route(env: Env) -> None:
    env.sign_in("sub-analyst-001")

    response = env.client.post(WRITE_URL, headers=env.csrf())

    assert "csrf" not in response.text


@pytest.mark.parametrize("method", ["PUT", "PATCH", "DELETE"])
def test_every_unsafe_method_is_checked(env: Env, method: str) -> None:
    env.sign_in("sub-analyst-001")

    assert env.client.request(method, WRITE_URL).status_code == 403
    assert env.client.request(method, WRITE_URL, headers=env.csrf()).status_code != 403


def test_safe_methods_need_no_csrf_header(env: Env) -> None:
    env.sign_in("sub-analyst-001")

    assert env.client.get(SESSION_URL).status_code == 200


def test_a_foreign_origin_is_refused_even_with_the_right_token(env: Env) -> None:
    env.sign_in("sub-analyst-001")
    headers = {**env.csrf(), "Origin": "https://evil.example"}

    assert env.client.post(WRITE_URL, headers=headers).status_code == 403


def test_the_configured_origin_is_accepted(env: Env) -> None:
    env.sign_in("sub-analyst-001")
    headers = {**env.csrf(), "Origin": "https://app.test"}

    assert "csrf" not in env.client.post(WRITE_URL, headers=headers).text


def test_a_cross_site_fetch_is_refused(env: Env) -> None:
    env.sign_in("sub-analyst-001")
    headers = {**env.csrf(), "Sec-Fetch-Site": "cross-site"}

    assert env.client.post(WRITE_URL, headers=headers).status_code == 403


def test_without_a_session_the_guard_has_nothing_to_check(env: Env) -> None:
    # No cookie means no authority to ride: the guard steps aside and the route decides.
    assert env.client.post(WRITE_URL).status_code != 403


# -------------------------------------------------------------------- idle and expiry


def test_an_idle_session_is_refused_and_its_cookie_cleared(env: Env) -> None:
    _cookie_for(env, "sub-analyst-001", ago=timedelta(minutes=31))

    response = env.client.get(SESSION_URL)

    assert response.status_code == 401
    assert "max-age=0" in response.headers["set-cookie"].lower()


def test_a_session_just_inside_the_idle_window_works(env: Env) -> None:
    _cookie_for(env, "sub-analyst-001", ago=timedelta(minutes=29))

    assert env.client.get(SESSION_URL).status_code == 200


def test_activity_renews_the_cookie_without_moving_the_absolute_expiry(env: Env) -> None:
    issued = datetime.now(UTC) - timedelta(minutes=20)
    token = env.codec.issue("sub-analyst-001", env.seed.tenant_id, now=issued)
    before = env.codec.verify(token)
    assert before is not None
    env.client.cookies.set(SESSION_COOKIE, token, domain="app.test", path="/")

    response = env.client.get(SESSION_URL)

    renewed = env.client.cookies.get(SESSION_COOKIE)
    assert renewed is not None
    assert renewed != token
    after = env.codec.verify(renewed)
    assert after is not None
    assert after.expires_at == before.expires_at
    assert after.issued_at == before.issued_at
    assert after.last_seen > before.last_seen
    assert "samesite=strict" in response.headers["set-cookie"].lower()


def test_the_csrf_token_survives_a_renewal(env: Env) -> None:
    _cookie_for(env, "sub-analyst-001", ago=timedelta(minutes=20))
    first = env.client.get(SESSION_URL).json()["csrf_token"]

    assert env.client.get(SESSION_URL).json()["csrf_token"] == first


def test_an_eight_hour_session_ends_even_when_it_is_never_idle(env: Env) -> None:
    codec = SessionCodec(KEY)
    start = datetime.now(UTC) - timedelta(hours=8, minutes=1)
    claims = codec.verify(codec.issue("sub-analyst-001", env.seed.tenant_id, now=start), now=start)
    assert claims is not None
    # Renewed a minute ago, so it is not idle, but the absolute limit has passed.
    token = codec.renew(claims, now=datetime.now(UTC) - timedelta(minutes=1))
    env.client.cookies.set(SESSION_COOKIE, token, domain="app.test", path="/")

    assert env.client.get(SESSION_URL).status_code == 401


def test_codec_idle_and_renew_rules() -> None:
    codec = SessionCodec(KEY, idle_timeout=timedelta(minutes=5))
    tenant = uuid.uuid4()
    t0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    claims = codec.verify(codec.issue("s", tenant, now=t0), now=t0)
    assert claims is not None

    assert codec.verify(codec.issue("s", tenant, now=t0), now=t0 + timedelta(minutes=4)) is not None
    assert codec.verify(codec.issue("s", tenant, now=t0), now=t0 + timedelta(minutes=5)) is None
    renewed = codec.renew(claims, now=t0 + timedelta(minutes=4))
    assert codec.verify(renewed, now=t0 + timedelta(minutes=8)) is not None
    assert codec.verify(renewed, now=t0 + timedelta(hours=8)) is None


def test_codec_refuses_a_non_ascii_or_foreign_token() -> None:
    codec = SessionCodec(KEY)

    assert codec.verify("caf\u00e9.sig") is None
    assert codec.verify_login("caf\u00e9.sig") is None
    login = codec.issue_login(
        __import__("app.core.session", fromlist=["LoginTransaction"]).LoginTransaction(
            "s", "n", "/"
        )
    )
    assert codec.verify(login) is None  # a sign-in cookie is not a session
    assert codec.verify_login(codec.issue("s", uuid.uuid4())) is None  # nor the reverse


# ------------------------------------------------------------------ forced sign-out


def test_removing_the_role_signs_the_user_out_at_once(env: Env, session: Session) -> None:
    env.sign_in("sub-analyst-001")
    assert env.client.get(SESSION_URL).status_code == 200

    session.execute(delete(RoleAssignment).where(RoleAssignment.user_id == env.seed.author_id))
    session.commit()

    response = env.client.get(SESSION_URL)
    assert response.status_code == 401
    assert "max-age=0" in response.headers["set-cookie"].lower()


# --------------------------------------------------------------------------- logout


def test_logout_needs_the_csrf_header(env: Env) -> None:
    env.sign_in("sub-analyst-001")

    assert env.client.post(LOGOUT).status_code == 403
    assert env.client.get(SESSION_URL).status_code == 200


def test_logout_clears_the_cookie_audits_and_returns_the_idp_url(env: Env) -> None:
    env.sign_in("sub-analyst-001")
    headers = env.csrf()

    response = env.client.post(LOGOUT, headers=headers)

    assert response.status_code == 200
    assert response.json()["end_session_url"].startswith("https://idp.test/logout")
    assert "max-age=0" in response.headers["set-cookie"].lower()
    assert SESSION_COOKIE not in env.client.cookies
    assert env.client.get(SESSION_URL).status_code == 401
    assert env.audit_types() == ["sign_in", "sign_out"]


def test_logout_without_a_session_is_harmless(env: Env) -> None:
    response = env.client.post(LOGOUT)

    assert response.status_code == 200
    assert env.audit_types() == []


def test_logout_when_the_idp_has_no_end_session_endpoint(env: Env) -> None:
    env.idp.end_session = None
    env.sign_in("sub-analyst-001")

    assert env.client.post(LOGOUT, headers=env.csrf()).json() == {"end_session_url": None}


def test_the_session_view_is_never_cached_and_holds_no_secret(env: Env) -> None:
    env.sign_in("sub-analyst-001")

    response = env.client.get(SESSION_URL)

    assert response.headers["cache-control"] == "no-store"
    assert set(response.json()) == {
        "user_id",
        "roles",
        "csrf_token",
        "expires_at",
        "idle_timeout_seconds",
    }
