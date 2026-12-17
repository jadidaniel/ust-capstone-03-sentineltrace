"""Per-user fixed-window limiter (core/ratelimit.py), tested against fakeredis."""

import fakeredis
import pytest
from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient
from redis import Redis

from app.core.errors import register_problem_handlers
from app.core.ratelimit import (
    RateLimiter,
    RateLimiterUnavailableError,
    rate_limit,
    rate_limit_key,
)

ROUTE = "drafting"


def _limiter() -> tuple[RateLimiter, Redis]:
    client = fakeredis.FakeRedis()
    return RateLimiter(client), client


def _dead_redis() -> Redis:
    # Nothing listens on port 1: the connection fails at once, like a dead Redis.
    return Redis(host="127.0.0.1", port=1, socket_connect_timeout=0.2, socket_timeout=0.2)


def test_limit_is_enforced_within_the_window() -> None:
    limiter, _ = _limiter()
    key = rate_limit_key(ROUTE, "user-1")

    decisions = [limiter.allow(key, limit=3, window_s=60) for _ in range(4)]

    assert [d.allowed for d in decisions] == [True, True, True, False]
    assert decisions[0].retry_after == 0


def test_retry_after_is_the_remaining_window() -> None:
    limiter, client = _limiter()
    key = rate_limit_key(ROUTE, "user-1")
    for _ in range(2):
        limiter.allow(key, limit=2, window_s=60)

    client.expire(key, 17)
    denied = limiter.allow(key, limit=2, window_s=60)

    assert denied.allowed is False
    assert denied.retry_after == 17


def test_retry_after_is_the_full_window_on_a_fresh_window() -> None:
    limiter, _ = _limiter()
    key = rate_limit_key(ROUTE, "user-1")
    for _ in range(3):
        limiter.allow(key, limit=2, window_s=60)  # third one is denied

    denied = limiter.allow(key, limit=2, window_s=60)

    assert denied.allowed is False
    assert 59 <= denied.retry_after <= 60


def test_window_reset_admits_again() -> None:
    limiter, client = _limiter()
    key = rate_limit_key(ROUTE, "user-1")
    for _ in range(2):
        limiter.allow(key, limit=2, window_s=60)
    assert limiter.allow(key, limit=2, window_s=60).allowed is False

    client.delete(key)  # the window has ended

    assert limiter.allow(key, limit=2, window_s=60).allowed is True


def test_every_counted_key_has_an_expiry() -> None:
    limiter, client = _limiter()
    key = rate_limit_key(ROUTE, "user-1")

    limiter.allow(key, limit=5, window_s=60)
    limiter.allow(key, limit=5, window_s=60)

    assert client.ttl(key) > 0


def test_separate_users_are_independent() -> None:
    limiter, _ = _limiter()
    alice = rate_limit_key(ROUTE, "alice")
    bob = rate_limit_key(ROUTE, "bob")
    for _ in range(2):
        limiter.allow(alice, limit=2, window_s=60)

    assert limiter.allow(alice, limit=2, window_s=60).allowed is False
    assert limiter.allow(bob, limit=2, window_s=60).allowed is True


def test_separate_routes_are_independent() -> None:
    assert rate_limit_key("drafting", "u1") != rate_limit_key("onboarding", "u1")
    assert rate_limit_key("drafting", "u1") == "rl:v1:drafting:u1"


@pytest.mark.parametrize(
    ("route", "user"),
    [
        ("Drafting", "u1"),
        ("drafting/x", "u1"),
        ("drafting", ""),
        ("drafting", "u 1"),
        ("d", "a" * 129),
    ],
)
def test_key_rejects_values_outside_the_identifier_shape(route: str, user: str) -> None:
    with pytest.raises(ValueError, match="must be"):
        rate_limit_key(route, user)


def test_redis_failure_refuses_the_limit_check() -> None:
    limiter = RateLimiter(_dead_redis())

    with pytest.raises(RateLimiterUnavailableError):
        limiter.allow(rate_limit_key(ROUTE, "user-1"), limit=10, window_s=60)


# ------------------------------------------------------------------ dependency
def _app(limiter: RateLimiter | None) -> FastAPI:
    app = FastAPI()
    register_problem_handlers(app)
    if limiter is not None:
        app.state.rate_limiter = limiter

    def user_from_header(request: Request) -> str | None:
        return request.headers.get("x-test-user")

    # Dummy route only: nothing in the real app is registered with this dependency yet.
    draft_limit = rate_limit(ROUTE, limit=2, user_id_from=user_from_header)

    @app.post("/dummy/draft", dependencies=[Depends(draft_limit)])
    def dummy_draft() -> dict[str, str]:
        return {"ok": "yes"}

    return app


def test_dependency_returns_429_with_retry_after_and_problem_body() -> None:
    limiter, client_redis = _limiter()
    client = TestClient(_app(limiter))
    headers = {"x-test-user": "user-7"}

    first = [client.post("/dummy/draft", headers=headers) for _ in range(2)]
    denied = client.post("/dummy/draft", headers=headers)

    assert [r.status_code for r in first] == [200, 200]
    assert denied.status_code == 429
    assert 1 <= int(denied.headers["Retry-After"]) <= 60
    assert denied.headers["content-type"].startswith("application/problem+json")
    body = denied.json()
    assert set(body) == {"type", "title", "status"}  # no echoed values
    assert body["status"] == 429
    assert "user-7" not in denied.text
    assert client_redis.exists(rate_limit_key(ROUTE, "user-7"))


def test_dependency_counts_users_separately() -> None:
    client = TestClient(_app(_limiter()[0]))

    for _ in range(2):
        client.post("/dummy/draft", headers={"x-test-user": "a"})

    assert client.post("/dummy/draft", headers={"x-test-user": "a"}).status_code == 429
    assert client.post("/dummy/draft", headers={"x-test-user": "b"}).status_code == 200


def test_dependency_refuses_with_503_when_redis_is_down() -> None:
    client = TestClient(_app(RateLimiter(_dead_redis())))

    response = client.post("/dummy/draft", headers={"x-test-user": "a"})

    assert response.status_code == 503
    assert "Retry-After" not in response.headers


def test_dependency_refuses_with_503_when_no_limiter_is_installed() -> None:
    client = TestClient(_app(None))

    assert client.post("/dummy/draft", headers={"x-test-user": "a"}).status_code == 503


def test_dependency_refuses_with_401_when_no_user_is_known() -> None:
    client = TestClient(_app(_limiter()[0]))

    assert client.post("/dummy/draft").status_code == 401


def test_factory_rejects_bad_route_name_and_limit() -> None:
    with pytest.raises(ValueError, match="route name"):
        rate_limit("Bad Route", 10)
    with pytest.raises(ValueError, match="route name"):
        rate_limit(ROUTE, 0)
