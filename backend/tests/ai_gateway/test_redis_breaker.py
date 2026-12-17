"""Redis-backed breaker (ai_gateway/breaker.py), tested with fakeredis and an injected clock."""

from types import SimpleNamespace

import fakeredis
import httpx
import pytest
from fakeredis import FakeServer
from redis import Redis

from app.modules.ai_gateway.breaker import CLOSED, HALF_OPEN, OPEN, RedisCircuitBreaker
from app.modules.ai_gateway.router import LLMRouter

MSGS = [{"role": "user", "content": "masked [REDACTED:PAN]"}]
ENV = {"OLLAMA_BASE_URL": "http://localhost:11434", "OLLAMA_MODEL": "llama3.1:8b"}


class Clock:
    def __init__(self, now: float = 1_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def _breaker(
    server: FakeServer, clock: Clock, *, threshold: int = 3, cooldown: float = 30.0
) -> RedisCircuitBreaker:
    client = fakeredis.FakeRedis(server=server)
    return RedisCircuitBreaker(
        client, name="claude", failure_threshold=threshold, cooldown_s=cooldown, clock=clock
    )


def _trip(breaker: RedisCircuitBreaker, threshold: int = 3) -> None:
    for _ in range(threshold):
        assert breaker.allow() is True
        breaker.record_failure()


def test_closed_to_open_after_threshold_failures() -> None:
    clock = Clock()
    breaker = _breaker(FakeServer(), clock, threshold=3)

    for _ in range(2):
        assert breaker.allow() is True
        breaker.record_failure()
    assert breaker.state == CLOSED

    assert breaker.allow() is True
    breaker.record_failure()

    assert breaker.state == OPEN


def test_success_clears_the_failure_count() -> None:
    clock = Clock()
    breaker = _breaker(FakeServer(), clock, threshold=2)
    breaker.record_failure()
    breaker.record_success()

    breaker.record_failure()

    assert breaker.state == CLOSED


def test_open_refuses_calls_until_the_cooldown_passes() -> None:
    clock = Clock()
    breaker = _breaker(FakeServer(), clock, threshold=3, cooldown=30.0)
    _trip(breaker)

    clock.now += 29
    assert breaker.state == OPEN
    assert breaker.allow() is False


def test_cooldown_moves_the_breaker_to_half_open() -> None:
    clock = Clock()
    breaker = _breaker(FakeServer(), clock, threshold=3, cooldown=30.0)
    _trip(breaker)

    clock.now += 30
    assert breaker.state == HALF_OPEN


def test_half_open_allows_exactly_one_probe_when_two_callers_race() -> None:
    clock = Clock()
    breaker = _breaker(FakeServer(), clock, threshold=3, cooldown=30.0)
    _trip(breaker)
    clock.now += 30

    first = breaker.allow()  # the probe
    second = breaker.allow()  # races the probe before it reports back

    assert (first, second) == (True, False)
    assert breaker.state == HALF_OPEN


def test_probe_success_closes_the_breaker() -> None:
    clock = Clock()
    breaker = _breaker(FakeServer(), clock, threshold=3, cooldown=30.0)
    _trip(breaker)
    clock.now += 30
    assert breaker.allow() is True

    breaker.record_success()

    assert breaker.state == CLOSED
    assert breaker.allow() is True
    assert breaker.allow() is True  # closed admits every caller


def test_probe_failure_reopens_with_a_fresh_cooldown() -> None:
    clock = Clock()
    breaker = _breaker(FakeServer(), clock, threshold=3, cooldown=30.0)
    _trip(breaker)
    clock.now += 30
    assert breaker.allow() is True

    breaker.record_failure()

    assert breaker.state == OPEN
    clock.now += 29
    assert breaker.allow() is False
    clock.now += 1
    assert breaker.state == HALF_OPEN


def test_expired_probe_lock_lets_a_new_probe_through() -> None:
    clock = Clock()
    server = FakeServer()
    breaker = _breaker(server, clock, threshold=3, cooldown=30.0)
    _trip(breaker)
    clock.now += 30
    assert breaker.allow() is True  # probe never reports back

    # The lock has a TTL in Redis; simulate its expiry directly.
    fakeredis.FakeRedis(server=server).delete(breaker._probe_key)

    assert breaker.allow() is True


def test_two_instances_share_state_through_the_same_store() -> None:
    clock = Clock()
    server = FakeServer()
    replica_a = _breaker(server, clock, threshold=3, cooldown=30.0)
    replica_b = _breaker(server, clock, threshold=3, cooldown=30.0)

    _trip(replica_a)

    assert replica_b.state == OPEN
    assert replica_b.allow() is False

    clock.now += 30
    assert replica_a.allow() is True  # replica A wins the probe
    assert replica_b.allow() is False  # replica B sees the same probe lock

    replica_a.record_success()
    assert replica_b.state == CLOSED
    assert replica_b.allow() is True


def test_store_outage_sends_calls_to_the_fallback_and_never_raises() -> None:
    dead = Redis(host="127.0.0.1", port=1, socket_connect_timeout=0.2, socket_timeout=0.2)
    breaker = RedisCircuitBreaker(dead, name="claude", clock=Clock())

    assert breaker.allow() is False
    breaker.record_failure()
    breaker.record_success()
    assert breaker.state == OPEN


def test_invalid_settings_are_rejected() -> None:
    client = fakeredis.FakeRedis()
    with pytest.raises(ValueError, match="failure_threshold"):
        RedisCircuitBreaker(client, failure_threshold=0)
    with pytest.raises(ValueError, match="cooldown_s"):
        RedisCircuitBreaker(client, cooldown_s=0)


# ------------------------------------------------------------- router connection
class FakeClaude:
    def __init__(self, error: Exception) -> None:
        self.error, self.calls = error, 0
        self.messages = self

    def create(self, **_kwargs: object) -> SimpleNamespace:
        self.calls += 1
        raise self.error


def _ollama() -> httpx.Client:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"message": {"content": "local"}})

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_router_takes_the_redis_breaker_and_shares_it_across_routers() -> None:
    clock = Clock()
    server = FakeServer()
    claude = FakeClaude(TimeoutError("t"))

    def router() -> LLMRouter:
        return LLMRouter(
            anthropic_client=claude,
            http_client=_ollama(),
            env=ENV,
            breaker=_breaker(server, clock, threshold=2, cooldown=999.0),
        )

    router().chat(MSGS)
    router().chat(MSGS)  # second failure opens the shared breaker
    result = router().chat(MSGS)

    assert claude.calls == 2  # the third router never reached Claude
    assert (result.provider_label, result.fallback_reason) == (
        "ollama_fallback",
        "CircuitBreakerOpen",
    )
    assert result.text == "local"
