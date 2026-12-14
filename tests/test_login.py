"""POST /auth/login: hashed demo accounts, server-decided role, generic errors, rate limit."""

import jwt
import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.demo_users import DemoUsers, hash_password, verify_password

SECRET = "x" * 40
PASSWORD = "Test-Only-Pass-1"  # synthetic test credential


@pytest.fixture(scope="module")
def users(tmp_path_factory):
    db = tmp_path_factory.mktemp("users") / "users.db"
    return DemoUsers.seed(db, [("analyst-1", "Test Analyst"), ("officer-1", "Test Officer")], PASSWORD)


@pytest.fixture(autouse=True)
def _users(users):
    global USERS
    USERS = users


def client(**kw) -> TestClient:
    opts = dict(secret=SECRET, officers=frozenset({"officer-1"}), mock_issuer=True, demo_users=USERS, pipeline=object())
    return TestClient(create_app(**{**opts, **kw}))


def login(c, user="analyst-1", password=PASSWORD):
    return c.post("/auth/login", json={"username": user, "password": password})


def test_hash_round_trip_and_salting():
    a, b = hash_password("pw"), hash_password("pw")
    assert a != b and verify_password("pw", a) and not verify_password("other", a)
    assert "pw" not in a and not verify_password("pw", "garbage")


def test_analyst_login_returns_token_name_and_role():
    r = login(client())
    assert r.status_code == 200
    body = r.json()
    assert body["role"] == "analyst" and body["display_name"] == "Test Analyst" and body["user_id"] == "analyst-1"
    claims = jwt.decode(body["access_token"], SECRET, algorithms=["HS256"])
    assert claims["sub"] == "analyst-1" and claims["role"] == "analyst"


def test_role_comes_from_the_officer_list_not_the_caller():
    c = client()
    assert login(c, "officer-1").json()["role"] == "officer"
    r = c.post("/auth/login", json={"username": "analyst-1", "password": PASSWORD, "role": "officer"})
    assert r.json()["role"] == "analyst"


@pytest.mark.parametrize("user,pw", [("analyst-1", "wrong"), ("nobody", PASSWORD), ("nobody", "wrong")])
def test_bad_login_gives_one_generic_message(user, pw):
    r = login(client(), user, pw)
    assert r.status_code == 401 and r.json()["detail"] == "Incorrect user name or password"


def test_login_is_rate_limited_per_user_and_source():
    c = client()
    codes = [login(c, "analyst-1", "wrong").status_code for _ in range(10)]
    assert codes[:8] == [401] * 8 and codes[8:] == [429, 429]
    assert login(c, "officer-1").status_code == 200  # another account is not locked out


def test_login_route_is_absent_when_the_mock_issuer_is_off():
    assert login(client(mock_issuer=False)).status_code == 404


def test_token_from_login_opens_the_api():
    c = client(report=None, pipeline=object())
    token = login(c).json()["access_token"]
    assert c.get("/cases", headers={"Authorization": f"Bearer {token}"}).status_code == 200


def test_passwords_are_stored_hashed_and_sql_injection_is_inert(users):
    import sqlite3

    stored = [r[0] for r in sqlite3.connect(users.path).execute("SELECT password_hash FROM users")]
    assert stored and all(h.startswith("pbkdf2_sha256$") and PASSWORD not in h for h in stored)
    assert users.authenticate("' OR '1'='1", "x") is None
    assert users.authenticate("analyst-1' --", PASSWORD) is None


def test_missing_database_means_nobody_can_sign_in(tmp_path):
    assert DemoUsers(tmp_path / "none.db").authenticate("analyst-1", PASSWORD) is None
