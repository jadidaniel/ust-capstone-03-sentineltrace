# ruff: noqa: ANN001, ANN002, ANN003, ANN201, ANN202, PT006, PT011, PT018  (prototype style; see README)
"""Tests for L1 gateway controls P01 (OIDC and virtual keys), P02 (breaker), P03 (endpoints)."""

from __future__ import annotations

import base64
import json

import httpx
import pytest

from app.modules.ai_gateway.guardrails import l1_gateway as l1
from app.modules.ai_gateway.guardrails.middleware import (
    GatewayState,
    GuardContext,
    GuardrailViolation,
)

SECRET = "s" * 48  # synthetic HMAC key, never a real secret
MASTER = "m" * 48
NOW = 1_800_000_000.0


def _token(**overrides) -> str:
    kwargs = {"secret": SECRET, "now": NOW}
    kwargs.update(overrides)
    return l1.mint_test_token(**kwargs)


def _violation(fn, *args, **kwargs) -> GuardrailViolation:
    with pytest.raises(GuardrailViolation) as info:
        fn(*args, **kwargs)
    return info.value


# --------------------------------------------------------------------------- P01 JWT
def test_valid_token_returns_claims():
    claims = l1.verify_jwt_hs256(_token(sub="analyst-1"), SECRET, now=NOW + 1)
    assert claims["sub"] == "analyst-1"
    assert claims["aud"] == "llm-router"


def test_bearer_prefix_is_accepted():
    claims = l1.verify_bearer(f"Bearer {_token()}", secret=SECRET, now=NOW + 1)
    assert claims["scope"] == "llm:invoke"


def test_missing_token_is_p01():
    for missing in (None, "", "   "):
        v = _violation(l1.verify_bearer, missing, secret=SECRET, now=NOW)
        assert v.control_id == "P01"


def test_wrong_signature_rejected():
    token = _token()
    head, payload, sig = token.split(".")
    tampered = f"{head}.{payload}.{'A' * len(sig)}"
    v = _violation(l1.verify_jwt_hs256, tampered, SECRET, now=NOW + 1)
    assert v.control_id == "P01"
    assert "signature" in v.reason


def test_wrong_secret_rejected():
    v = _violation(l1.verify_jwt_hs256, _token(), "x" * 48, now=NOW + 1)
    assert v.control_id == "P01"


def test_wrong_issuer_rejected():
    v = _violation(l1.verify_jwt_hs256, _token(iss="https://evil.example"), SECRET, now=NOW + 1)
    assert "issuer" in v.reason


def test_wrong_audience_rejected():
    v = _violation(l1.verify_jwt_hs256, _token(aud="other-service"), SECRET, now=NOW + 1)
    assert "audience" in v.reason


def test_expired_token_rejected():
    v = _violation(l1.verify_jwt_hs256, _token(ttl_s=60), SECRET, now=NOW + 3600)
    assert "expired" in v.reason


def test_missing_scope_rejected():
    v = _violation(l1.verify_jwt_hs256, _token(scope="llm:read"), SECRET, now=NOW + 1)
    assert "scope" in v.reason


def test_scope_as_list_claim_accepted():
    head = l1._b64url_encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    body = l1._b64url_encode(
        json.dumps(
            {
                "iss": l1.EXPECTED_ISSUER,
                "aud": "llm-router",
                "scope": ["llm:invoke"],
                "exp": NOW + 300,
            }
        ).encode()
    )
    sig = l1._b64url_encode(l1._sign(SECRET, f"{head}.{body}".encode()))
    assert l1.verify_jwt_hs256(f"{head}.{body}.{sig}", SECRET, now=NOW)["scope"] == ["llm:invoke"]


def test_alg_none_rejected():
    head = l1._b64url_encode(json.dumps({"alg": "none", "typ": "JWT"}).encode())
    body = l1._b64url_encode(
        json.dumps(
            {
                "iss": l1.EXPECTED_ISSUER,
                "aud": "llm-router",
                "scope": "llm:invoke",
                "exp": NOW + 300,
            }
        ).encode()
    )
    v = _violation(l1.verify_jwt_hs256, f"{head}.{body}.", SECRET, now=NOW)
    assert "algorithm" in v.reason


def test_malformed_token_rejected():
    for bad in ("abc", "a.b.c", "!!.!!.!!", base64.urlsafe_b64encode(b"[]").decode() + ".x.y"):
        assert _violation(l1.verify_jwt_hs256, bad, SECRET, now=NOW).control_id == "P01"


def test_missing_secret_fails_closed(monkeypatch):
    monkeypatch.delenv(l1.OIDC_SECRET_ENV, raising=False)
    v = _violation(l1.verify_bearer, _token(), now=NOW + 1)
    assert "secret" in v.reason


def test_short_secret_fails_closed():
    v = _violation(l1.verify_jwt_hs256, _token(), "short", now=NOW + 1)
    assert "secret" in v.reason


def test_env_secret_used_by_verify_bearer(monkeypatch):
    monkeypatch.setenv(l1.OIDC_SECRET_ENV, SECRET)
    assert l1.verify_bearer(_token(), now=NOW + 1)["sub"] == "test-user"


def test_make_p01_check_uses_token_source():
    check = l1.make_p01_check(lambda ctx: ctx.prompt, secret=SECRET, now=lambda: NOW + 1)
    ctx = GuardContext(user_id="u", tenant_id="t", prompt=_token())
    check(ctx, GatewayState(audit_path="unused.jsonl"))  # valid token: no raise
    bad = GuardContext(user_id="u", tenant_id="t", prompt="")
    with pytest.raises(GuardrailViolation) as info:
        check(bad, GatewayState(audit_path="unused.jsonl"))
    assert info.value.control_id == "P01"


def test_default_checks_entry_fails_closed():
    assert len(l1.CHECKS) == 1
    num, name, phase, fn = l1.CHECKS[0]
    assert (num, phase) == (1, "request") and name
    with pytest.raises(GuardrailViolation) as info:
        fn(
            GuardContext(user_id="u", tenant_id="t", prompt="hi"),
            GatewayState(audit_path="unused.jsonl"),
        )
    assert info.value.control_id == "P01"


def test_violation_text_does_not_echo_token():
    token = _token()
    v = _violation(l1.verify_jwt_hs256, token + "x", SECRET, now=NOW)
    assert token not in str(v) and SECRET not in str(v)


# --------------------------------------------------------------------------- P01 virtual keys
def test_virtual_key_is_per_service_and_deterministic():
    a = l1.derive_virtual_key("sar-drafter", "llm:invoke", MASTER)
    b = l1.derive_virtual_key("txn-analyzer", "llm:invoke", MASTER)
    assert a.startswith(l1.VIRTUAL_KEY_PREFIX) and a != b
    assert a == l1.derive_virtual_key("sar-drafter", "llm:invoke", MASTER)


def test_virtual_key_check_accepts_match_and_rejects_others():
    key = l1.derive_virtual_key("router", "llm:invoke", MASTER)
    l1.check_virtual_key(key, "router", "llm:invoke", MASTER)
    for bad_key in (
        None,
        "",
        key[:-1] + "0",
        l1.derive_virtual_key("router", "llm:invoke", "z" * 48),
    ):
        v = _violation(l1.check_virtual_key, bad_key, "router", "llm:invoke", MASTER)
        assert v.control_id == "P01"
    # a key for one service must not work for another
    v = _violation(l1.check_virtual_key, key, "sanctions-screen", "llm:invoke", MASTER)
    assert v.control_id == "P01"


def test_virtual_key_rejects_unknown_service_and_scope():
    assert "service" in _violation(l1.derive_virtual_key, "rogue", "llm:invoke", MASTER).reason
    assert "scope" in _violation(l1.derive_virtual_key, "router", "admin:*", MASTER).reason


def test_virtual_key_requires_master_secret():
    v = _violation(l1.derive_virtual_key, "router", "llm:invoke", "short")
    assert "master" in v.reason


# --------------------------------------------------------------------------- P02 breaker
class FakeClock:
    def __init__(self, t: float = 0.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def test_breaker_opens_after_threshold_and_blocks():
    clock = FakeClock()
    br = l1.CircuitBreaker(failure_threshold=2, cooldown_s=10, clock=clock)
    br.record_failure()
    assert br.state == "closed" and br.allow()
    br.record_failure()
    assert br.state == "open" and not br.allow()


def test_breaker_success_resets_failure_count():
    br = l1.CircuitBreaker(failure_threshold=2, clock=FakeClock())
    br.record_failure()
    br.record_success()
    br.record_failure()
    assert br.state == "closed"


def test_breaker_half_open_single_probe_then_recovers():
    clock = FakeClock()
    br = l1.CircuitBreaker(failure_threshold=1, cooldown_s=10, clock=clock)
    br.record_failure()
    clock.t = 9.9
    assert not br.allow()
    clock.t = 10.0
    assert br.state == "half_open"
    assert br.allow() and not br.allow()  # one probe only
    br.record_success()
    assert br.state == "closed" and br.allow()


def test_breaker_failed_probe_reopens():
    clock = FakeClock()
    br = l1.CircuitBreaker(failure_threshold=1, cooldown_s=5, clock=clock)
    br.record_failure()
    clock.t = 5.0
    assert br.allow()
    br.record_failure()
    assert br.state == "open" and not br.allow()
    clock.t = 10.0
    assert br.state == "half_open"


def test_breaker_rejects_bad_threshold():
    with pytest.raises(ValueError):
        l1.CircuitBreaker(failure_threshold=0)


@pytest.mark.parametrize(
    "status, exc, expected",
    [
        (429, None, True),
        (500, None, True),
        (503, None, True),
        (200, None, False),
        (400, None, False),
        (401, None, False),
        (None, None, False),
        (None, TimeoutError("slow"), True),
        (None, ConnectionError("reset"), True),
        (None, httpx.ConnectTimeout("t"), True),
        (None, httpx.ConnectError("refused"), True),
        (None, ValueError("bad input"), False),
    ],
)
def test_should_fallback(status, exc, expected):
    assert l1.should_fallback(status, exc) is expected


def test_forced_429_trips_breaker_and_switches_to_fallback():
    clock = FakeClock()
    br = l1.CircuitBreaker(failure_threshold=1, cooldown_s=30, clock=clock)
    primary_calls = []

    def primary():
        primary_calls.append(1)
        return 429, {"error": "rate limited"}

    def fallback():
        return "ollama-answer"

    assert l1.call_with_fallback(br, primary, fallback) == ("fallback", "ollama-answer")
    assert br.state == "open"
    # while open, the primary is not called at all
    assert l1.call_with_fallback(br, primary, fallback) == ("fallback", "ollama-answer")
    assert len(primary_calls) == 1


def test_primary_exception_timeout_falls_back():
    br = l1.CircuitBreaker(failure_threshold=1, clock=FakeClock())

    def primary():
        raise httpx.ReadTimeout("slow")

    assert l1.call_with_fallback(br, primary, lambda: "ollama") == ("fallback", "ollama")
    assert br.state == "open"


def test_non_fallback_exception_is_reraised_and_not_counted():
    br = l1.CircuitBreaker(failure_threshold=1, clock=FakeClock())

    def primary():
        raise ValueError("programming error")

    with pytest.raises(ValueError):
        l1.call_with_fallback(br, primary, lambda: "ollama")
    assert br.state == "closed"


def test_breaker_recovers_after_cooldown_through_call_helper():
    clock = FakeClock()
    br = l1.CircuitBreaker(failure_threshold=1, cooldown_s=30, clock=clock)
    l1.call_with_fallback(br, lambda: (429, None), lambda: "ollama")
    assert br.state == "open"
    clock.t = 31.0
    assert l1.call_with_fallback(br, lambda: (200, "claude"), lambda: "ollama") == (
        "primary",
        "claude",
    )
    assert br.state == "closed"


# --------------------------------------------------------------------------- P03 endpoints
GOOD_CLAUDE = "https://api.anthropic.com"
GOOD_OLLAMA = "http://localhost:11434"


def test_zdr_header_present_in_claude_config():
    headers = l1.zdr_headers()
    assert headers == {l1.ZDR_HEADER: "true"}
    assert l1.ZDR_HEADER.strip() and "\n" not in l1.ZDR_HEADER


@pytest.mark.parametrize(
    "claude, ollama",
    [
        (GOOD_CLAUDE, GOOD_OLLAMA),
        ("https://llmproxy.ustrnd.com/v1", "127.0.0.1:11434"),
        ("https://api.anthropic.com", "http://10.20.30.40:11434"),
        ("https://api.anthropic.com", "http://172.16.0.9:11434"),
        ("https://api.anthropic.com", "http://192.168.1.5:11434"),
    ],
)
def test_allowed_endpoints_pass(claude, ollama):
    l1.assert_private_endpoints(claude, ollama)


@pytest.mark.parametrize(
    "claude",
    [
        "http://api.anthropic.com",  # not https
        "https://evil.example.com",  # host not allowlisted
        "https://api.anthropic.com.evil.example",  # lookalike host
        "",
    ],
)
def test_bad_claude_endpoint_raises_p03(claude):
    with pytest.raises(GuardrailViolation) as info:
        l1.assert_private_endpoints(claude, GOOD_OLLAMA)
    assert info.value.control_id == "P03"


@pytest.mark.parametrize(
    "ollama",
    [
        "http://8.8.8.8:11434",  # public IP
        "http://ollama.example.com:11434",  # public hostname
        "http://172.32.0.1:11434",  # just outside 172.16/12
        "http://[::1]:11434",  # IPv6 not in the allowed set
        "",
    ],
)
def test_bad_ollama_host_raises_p03(ollama):
    with pytest.raises(GuardrailViolation) as info:
        l1.assert_private_endpoints(GOOD_CLAUDE, ollama)
    assert info.value.control_id == "P03"


def test_p03_is_not_in_checks():
    assert all(num != 3 for num, *_ in l1.CHECKS)
