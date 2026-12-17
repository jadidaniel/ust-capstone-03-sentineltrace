# ruff: noqa: ANN001, ANN003, ANN201, ANN202, ANN204, PT006, PT018  (prototype style; see README)
import json
from types import SimpleNamespace

import anthropic
import httpx
import pytest

from app.modules.ai_gateway.guardrails import mcp_pins
from app.modules.ai_gateway.guardrails.l1_gateway import ZDR_HEADER, CircuitBreaker
from app.modules.ai_gateway.guardrails.startup import StartupChecksFailed, run_startup_checks
from app.modules.ai_gateway.router import LLMRouter, LLMRouterError

MSGS = [{"role": "user", "content": "masked [REDACTED:PAN]"}]
ENV = {"OLLAMA_BASE_URL": "http://localhost:11434", "OLLAMA_MODEL": "llama3.1:8b"}


class FakeClaude:
    def __init__(self, error=None):
        self.error, self.calls, self.kwargs = error, 0, None
        self.messages = self

    def create(self, **kwargs):
        self.calls += 1
        self.kwargs = kwargs
        if self.error:
            raise self.error
        return SimpleNamespace(content=[SimpleNamespace(type="text", text="cloud")])


def ollama(status=200):
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        if status != 200:
            return httpx.Response(status)
        return httpx.Response(200, json={"message": {"content": "local"}})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    client.seen = seen
    return client


def status_error(code):
    resp = httpx.Response(code, request=httpx.Request("POST", "https://x"))
    cls = anthropic.RateLimitError if code == 429 else anthropic.InternalServerError
    return cls("boom", response=resp, body=None)


def test_healthy_claude_label_and_zdr_header():
    claude = FakeClaude()
    r = LLMRouter(anthropic_client=claude, http_client=ollama(), env=ENV).chat(MSGS)
    assert (r.provider, r.provider_label, r.fallback_used) == ("claude", "claude", False)
    assert claude.kwargs["extra_headers"][ZDR_HEADER] == "true"


@pytest.mark.parametrize(
    "err,reason",
    [
        (TimeoutError("t"), "TimeoutError"),
        (status_error(429), "RateLimitError"),
        (status_error(503), "InternalServerError"),
        (
            anthropic.APIConnectionError(request=httpx.Request("POST", "https://x")),
            "APIConnectionError",
        ),
    ],
)
def test_forced_failure_returns_fallback_with_label_and_reason(err, reason):
    http = ollama()
    r = LLMRouter(anthropic_client=FakeClaude(err), http_client=http, env=ENV).chat(MSGS)
    assert (r.provider, r.fallback_used) == ("ollama", True)
    assert r.provider_label == "ollama_fallback" and r.fallback_reason == reason
    assert http.seen[0]["messages"][-1]["content"] == MSGS[0]["content"]  # same masked prompt


def test_breaker_opens_and_skips_claude():
    claude = FakeClaude(TimeoutError("t"))
    router = LLMRouter(
        anthropic_client=claude,
        http_client=ollama(),
        env=ENV,
        breaker=CircuitBreaker(failure_threshold=2, cooldown_s=999),
    )
    for _ in range(2):
        router.chat(MSGS)
    r = router.chat(MSGS)
    assert claude.calls == 2  # third call never reached Claude
    assert r.provider_label == "ollama_fallback" and r.fallback_reason == "CircuitBreakerOpen"


def test_missing_key_still_falls_back_and_both_failing_raises():
    r = LLMRouter(http_client=ollama(), env=ENV).chat(MSGS)
    assert r.provider_label == "ollama_fallback"
    with pytest.raises(LLMRouterError):
        LLMRouter(
            anthropic_client=FakeClaude(TimeoutError()), http_client=ollama(500), env=ENV
        ).chat(MSGS)


# ------------------------------------------------------------ startup checks
def mcp_files(tmp_path, lock):
    cfg = tmp_path / "mcp.json"
    cfg.write_text(json.dumps({"mcpServers": {"s": {"command": "npx", "args": ["pkg@1.2.3"]}}}))
    lk = tmp_path / "lock.json"
    lk.write_text(json.dumps({"servers": lock}))
    return cfg, lk


GOOD_ENV = {
    "ANTHROPIC_BASE_URL": "https://api.anthropic.com",
    "OLLAMA_BASE_URL": "http://localhost:11434",
}


def checks(result):
    return {c.control: c for c in result.checks}


def test_unpinned_mcp_is_reported_not_passed(tmp_path):
    cfg, lk = mcp_files(tmp_path, {})
    res = run_startup_checks(env=GOOD_ENV, config_path=cfg, lock_path=lk)
    assert checks(res)["P03"].ok and checks(res)["P15"].status == "unpinned"
    assert not res.ok and res.enforce is False  # warn mode: no raise


def test_enforce_raises(tmp_path):
    cfg, lk = mcp_files(tmp_path, {})
    with pytest.raises(StartupChecksFailed) as exc:
        run_startup_checks(
            env={**GOOD_ENV, "STARTUP_GUARDS": "enforce"}, config_path=cfg, lock_path=lk
        )
    assert exc.value.result.enforce


def test_public_ollama_host_fails_p03(tmp_path):
    cfg, lk = mcp_files(tmp_path, {})
    res = run_startup_checks(
        env={**GOOD_ENV, "OLLAMA_BASE_URL": "http://8.8.8.8:11434"}, config_path=cfg, lock_path=lk
    )
    assert checks(res)["P03"].status == "failed"


def test_internal_ollama_service_name_allowed_only_when_configured(tmp_path, monkeypatch):
    cfg, lk = mcp_files(tmp_path, {})
    env = {**GOOD_ENV, "OLLAMA_BASE_URL": "http://ollama:11434"}
    assert (
        checks(run_startup_checks(env=env, config_path=cfg, lock_path=lk))["P03"].status == "failed"
    )
    monkeypatch.setenv("OLLAMA_INTERNAL_HOSTS", "ollama")
    assert checks(run_startup_checks(env=env, config_path=cfg, lock_path=lk))["P03"].ok


def test_mcp_tool_scan_matches_and_detects_change(tmp_path):
    tool = {"name": "t", "description": "d", "inputSchema": {}}
    cfg, lk = mcp_files(tmp_path, {"s": mcp_pins.fingerprints([tool])})
    ok = run_startup_checks(
        env=GOOD_ENV, config_path=cfg, lock_path=lk, tools_by_server={"s": [tool]}
    )
    assert ok.ok
    assert (
        checks(run_startup_checks(env=GOOD_ENV, config_path=cfg, lock_path=lk)).get("P15").status
        == "not_scanned"
    )
    bad = run_startup_checks(
        env=GOOD_ENV,
        config_path=cfg,
        lock_path=lk,
        tools_by_server={"s": [{**tool, "description": "poisoned"}]},
    )
    assert checks(bad)["P15"].status == "failed"


def test_repo_state_is_unpinned():
    res = run_startup_checks(env=GOOD_ENV, enforce=False)
    assert checks(res)["P15"].status in {"unpinned", "not_scanned", "ok"}
