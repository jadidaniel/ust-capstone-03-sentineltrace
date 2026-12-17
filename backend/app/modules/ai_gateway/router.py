# ruff: noqa: ANN401, E501  (prototype style; see README)
"""LLM router: Claude (Anthropic) is primary, local Ollama is the fallback.

Every LLM call in the project must go through ``LLMRouter.chat``.
Only exception classes and provider names are logged, never prompt or response text.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import anthropic
import httpx
from anthropic import Anthropic
from dotenv import load_dotenv

from app.modules.ai_gateway.guardrails.l1_gateway import (
    OPEN,
    CircuitBreaker,
    call_with_fallback,
    should_fallback,
    zdr_headers,
)

log = logging.getLogger(__name__)

PRIMARY_MODEL_DEFAULT = "claude-sonnet-5-gama"
OLLAMA_URL_DEFAULT = "http://localhost:11434"
OLLAMA_MODEL_DEFAULT = "llama3.1:8b"
DEFAULT_TIMEOUT_S = 30.0
OLLAMA_TIMEOUT_DEFAULT_S = 180.0  # local 8B models on CPU need ~100 s for a full SAR narrative


class LLMRouterError(RuntimeError):
    """Raised when both the primary and the fallback provider fail."""


def _ollama_message(message: Mapping[str, Any]) -> dict[str, Any]:
    """Ollama takes plain text plus a separate ``images`` list of base64 strings."""
    content = message.get("content")
    if not isinstance(content, list):
        return {"role": message["role"], "content": content}
    text = "".join(b.get("text", "") for b in content if b.get("type") == "text")
    images = [b["source"]["data"] for b in content if b.get("type") == "image"]
    out: dict[str, Any] = {"role": message["role"], "content": text}
    if images:
        out["images"] = images
    return out


@dataclass(frozen=True)
class ChatResult:
    text: str
    provider: str  # "claude" or "ollama"
    model: str
    fallback_used: bool
    fallback_reason: str | None = None  # exception class name only
    provider_label: str = "claude"  # FR-07: "claude" or "ollama_fallback"


class LLMRouter:
    def __init__(
        self,
        *,
        anthropic_client: Any | None = None,
        http_client: httpx.Client | None = None,
        env: Mapping[str, str] | None = None,
        timeout: float = DEFAULT_TIMEOUT_S,
        ollama_timeout: float | None = None,
        breaker: CircuitBreaker | None = None,
    ) -> None:
        load_dotenv()
        env = os.environ if env is None else env

        self.claude_model = env.get("ANTHROPIC_MODEL") or PRIMARY_MODEL_DEFAULT
        self.ollama_url = (env.get("OLLAMA_BASE_URL") or OLLAMA_URL_DEFAULT).rstrip("/")
        self.ollama_model = env.get("OLLAMA_MODEL") or OLLAMA_MODEL_DEFAULT
        self.ollama_timeout = (
            ollama_timeout
            if ollama_timeout is not None
            else float(env.get("OLLAMA_TIMEOUT_S") or OLLAMA_TIMEOUT_DEFAULT_S)
        )

        # Host only (e.g. https://llmproxy.example.com); the SDK appends /v1/messages.
        self.claude_base_url = (env.get("ANTHROPIC_BASE_URL") or "").rstrip("/") or None

        api_key = env.get("ANTHROPIC_API_KEY")
        if anthropic_client is not None:
            self._anthropic = anthropic_client
        elif api_key:
            self._anthropic = Anthropic(
                api_key=api_key,
                base_url=self.claude_base_url,
                timeout=timeout,
                max_retries=1,
            )
        else:
            self._anthropic = None  # no key: Claude is unavailable, so fall back

        self.breaker = breaker or CircuitBreaker()  # P02
        self._http = http_client or httpx.Client(timeout=self.ollama_timeout)

    def status(self) -> dict[str, str]:
        """Provider health for the UI. Makes no model call, so it costs no tokens.

        Claude: ``not_configured`` (no key), ``circuit_open`` (breaker open), ``recovering`` (half-open) or
        ``ready`` (configured and breaker closed; this does not prove the proxy is reachable).
        Ollama: ``up`` if its tag list answers within two seconds, otherwise ``down``.
        """
        if self._anthropic is None:
            claude = "not_configured"
        else:
            state = self.breaker.state
            claude = (
                "circuit_open" if state == OPEN else "ready" if state == "closed" else "recovering"
            )
        try:
            ollama = (
                "up"
                if self._http.get(f"{self.ollama_url}/api/tags", timeout=2).status_code == 200
                else "down"
            )
        except Exception:
            ollama = "down"
        return {"claude": claude, "ollama": ollama}

    def chat(
        self,
        messages: Sequence[Mapping[str, str]],
        system: str | None = None,
        max_tokens: int = 1024,
    ) -> ChatResult:
        """Send messages to Claude through the P02 breaker; on failure use Ollama.

        The caller passes already-masked messages; the same payload goes to either provider.
        """
        failure: list[str] = []
        ollama_failed: list[Exception] = []

        def primary() -> tuple[int | None, str]:
            try:
                return 200, self._call_claude(messages, system, max_tokens)
            except Exception as exc:
                failure.append(type(exc).__name__)
                status = getattr(exc, "status_code", None)
                if isinstance(status, int) and should_fallback(status, None):
                    return status, ""  # 429 / 5xx: counts against the breaker
                if isinstance(exc, (anthropic.APITimeoutError, anthropic.APIConnectionError)):
                    raise TimeoutError(type(exc).__name__) from exc  # counts against the breaker
                raise

        def fallback() -> str:
            if not failure:
                failure.append("CircuitBreakerOpen")
            try:
                return self._call_ollama(messages, system)
            except Exception as exc:
                ollama_failed.append(exc)
                raise

        try:
            route, text = call_with_fallback(self.breaker, primary, fallback)
        except Exception as exc:
            if not failure:
                raise
            if not ollama_failed:
                # An error the breaker does not count (missing key, 4xx): still fall back.
                log.warning("Primary provider failed (%s); falling back to Ollama", failure[0])
                try:
                    text = self._call_ollama(messages, system)
                except Exception as exc2:
                    ollama_failed.append(exc2)
                else:
                    return ChatResult(
                        text, "ollama", self.ollama_model, True, failure[0], "ollama_fallback"
                    )
            raise LLMRouterError(
                f"Both providers failed (claude: {failure[0]}, "
                f"ollama: {type(ollama_failed[0]).__name__})"
            ) from exc
        if route == "primary":
            return ChatResult(text, "claude", self.claude_model, fallback_used=False)
        log.warning("Primary provider unavailable (%s); served by Ollama", failure[0])
        return ChatResult(text, "ollama", self.ollama_model, True, failure[0], "ollama_fallback")

    def _call_claude(
        self,
        messages: Sequence[Mapping[str, str]],
        system: str | None,
        max_tokens: int,
    ) -> str:
        if self._anthropic is None:
            raise LLMRouterError("ANTHROPIC_API_KEY is not set")
        kwargs: dict[str, Any] = {
            "model": self.claude_model,
            "max_tokens": max_tokens,
            "messages": list(messages),
        }
        if system:
            kwargs["system"] = system
        kwargs["extra_headers"] = zdr_headers()  # P03: request zero data retention
        resp = self._anthropic.messages.create(**kwargs)
        return "".join(b.text for b in resp.content if getattr(b, "type", None) == "text")

    def _call_ollama(self, messages: Sequence[Mapping[str, Any]], system: str | None) -> str:
        chat_messages: list[dict[str, Any]] = []
        if system:
            chat_messages.append({"role": "system", "content": system})
        chat_messages.extend(_ollama_message(m) for m in messages)
        payload = {"model": self.ollama_model, "messages": chat_messages, "stream": False}
        resp = self._http.post(f"{self.ollama_url}/api/chat", json=payload)
        resp.raise_for_status()
        return resp.json()["message"]["content"]
