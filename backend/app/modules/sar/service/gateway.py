"""Adapter from the sar module's ``ModelGateway`` port to the ai_gateway module.

All model calls go through ``LLMRouter.chat`` (Claude primary, Ollama fallback) inside the
guardrail pipeline (P02 to P24), exactly as in the prototype. This is the only place in the
sar module that touches the router. Nothing here imports a provider SDK or an HTTP client.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Sequence

from app.modules.ai_gateway.guardrails.middleware import (
    AI_LABEL,
    Document,
    GatewayState,
    GuardContext,
    GuardrailPipeline,
    OBOToken,
    _scrub_card_gov,
    _scrub_email_phone,
    _scrub_secrets,
)
from app.modules.ai_gateway.router import ChatResult, LLMRouter, LLMRouterError
from app.modules.sar.schemas.ports import (
    GatewayBlockedError,
    GatewayUnavailableError,
    ModelOutput,
)

_TENANT_ROLE = "analyst"


def mask_text(text: str) -> str:
    """Mask cards, IBANs, government IDs, emails, phones and secrets (CLAUDE.md section 4).

    The pipeline's P04 redaction covers the prompt, not the document blocks, so the ledger
    text is masked here before it is handed over. Uses the ai_gateway scrubbers unchanged.
    """
    text, _ = _scrub_card_gov(text)
    text, _emails, _phones = _scrub_email_phone(text)
    text, _ = _scrub_secrets(text)
    return text


class AiGatewayClient:
    def __init__(self, router: LLMRouter, state: GatewayState | None = None) -> None:
        self._router = router
        self._pipeline = GuardrailPipeline(state or GatewayState())

    def complete(
        self,
        *,
        tenant_id: uuid.UUID,
        actor_id: uuid.UUID,
        case_id: uuid.UUID,
        prompt: str,
        documents: Sequence[tuple[str, str]],
        max_tokens: int,
    ) -> ModelOutput:
        actor, tenant = str(actor_id), str(tenant_id)
        docs = [
            Document(doc_id, tenant, mask_text(text), frozenset({actor}))
            for doc_id, text in documents
        ]
        results: list[ChatResult] = []

        def call(system: str, user_text: str) -> tuple[str, str]:
            try:
                result = self._router.chat(
                    [{"role": "user", "content": user_text}], system=system, max_tokens=max_tokens
                )
            except LLMRouterError as exc:
                raise GatewayUnavailableError from exc
            results.append(result)
            return result.text, result.provider

        ctx = GuardContext(
            user_id=actor,
            tenant_id=tenant,
            prompt=prompt,
            role=_TENANT_ROLE,
            action="summarize",
            model=self._router.claude_model,
            estimated_tokens=max_tokens + 1000,
            documents=docs,
            obo=OBOToken(actor, "llm-router", frozenset({"summarize"}), time.time() + 300),
        )
        outcome = self._pipeline.run(ctx, call)
        if outcome.status != "allowed" or outcome.text is None or not results:
            raise GatewayBlockedError(outcome.blocked_by or "unknown", "guardrail_blocked")
        chat = results[-1]
        return ModelOutput(
            text=outcome.text,
            provider=chat.provider,
            provider_label=chat.provider_label,
            model_id=chat.model,
            labels=tuple(outcome.labels) or (AI_LABEL,),
        )
