"""Image (face) screening for KYC onboarding: phase 2 of the plan.

The customer photo is compared with labelled watchlist reference photos by the vision model. Every call goes
through ``LLMRouter.chat`` (Claude, Ollama fallback) and through ``GuardrailPipeline`` on the request and the
response, as CLAUDE.md requires. The prompt carries no names, addresses or mobile numbers; only the images and
their entity IDs.

Output is strict JSON. Anything else, or a low-confidence answer, is reported as ``inconclusive`` and raises no
alert. Image matching is a triage signal for a human; it is unreliable and can be biased.
"""

from __future__ import annotations

import base64
import json
import re
import time
import uuid
from typing import Any, Sequence

from app.audit import audit_span
from app.guardrails.middleware import AI_LABEL, GuardContext, GuardrailPipeline, GatewayState, OBOToken
from app.kyc_screening import WatchEntry, sanitize_photo

TENANT = "ust-kyc"
MATCH_CONFIDENCE = 0.85  # at or above this the answer is a match; below it, inconclusive
MAX_REFERENCES = 20  # bounds the cost of one comparison
MAX_TOKENS = 200
ENTITY_ID_RE = re.compile(r"^WL-\d{3}$")

PROMPT = (
    "KYC watchlist check. Image 1 is a customer onboarding photo. Each later image is a labelled watchlist "
    "reference photo, labelled with its entity ID. Decide whether the customer photo shows the same person as "
    "one reference photo. Reply with JSON only, no other text: "
    '{"entity_id": "<reference entity ID or null>", "confidence": <number from 0 to 1>, "reason": "<short>"}. '
    "Use null when no reference matches. Compare faces only; do not state anyone's identity."
)


class ImageScreenError(RuntimeError):
    pass


def _b64(png: bytes) -> dict[str, Any]:
    return {
        "type": "image",
        "source": {"type": "base64", "media_type": "image/png", "data": base64.b64encode(png).decode("ascii")},
    }


def build_content(customer_png: bytes, references: Sequence[tuple[str, bytes]]) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = [{"type": "text", "text": "Customer photo:"}, _b64(customer_png)]
    for entity_id, png in references:
        blocks.append({"type": "text", "text": f"Watchlist reference {entity_id}:"})
        blocks.append(_b64(png))
    blocks.append({"type": "text", "text": PROMPT})
    return blocks


def parse_answer(text: str, reference_ids: set[str]) -> dict[str, Any]:
    """Strict parse of the model's JSON. Unknown IDs or bad shapes become an inconclusive result."""
    try:
        body = json.loads(text.strip())
    except (ValueError, TypeError):
        return {"status": "inconclusive", "reason": "model answer was not valid JSON"}
    if not isinstance(body, dict):
        return {"status": "inconclusive", "reason": "model answer had the wrong shape"}
    entity = body.get("entity_id")
    try:
        confidence = float(body.get("confidence", 0))
    except (TypeError, ValueError):
        return {"status": "inconclusive", "reason": "model confidence was not a number"}
    reason = str(body.get("reason", ""))[:200]
    if entity is None:
        return {"status": "no_match", "reason": reason, "confidence": confidence}
    if not isinstance(entity, str) or entity not in reference_ids or not ENTITY_ID_RE.match(entity):
        return {"status": "inconclusive", "reason": "model named an unknown reference"}
    if confidence < MATCH_CONFIDENCE:
        return {"status": "inconclusive", "reason": "confidence below threshold", "confidence": confidence}
    return {"status": "match", "entity_id": entity, "confidence": confidence, "reason": reason}


def screen_face(
    photo: bytes,
    references: list[WatchEntry],
    reference_photos: dict[str, bytes],
    router: Any,
    *,
    actor: str,
    case_id: str,
    guard_state: GatewayState | None = None,
) -> dict[str, Any]:
    """Return the image result used by ``app.kyc_screening.screen_image``."""
    customer_png = sanitize_photo(photo)  # input control: type, size, dimensions, metadata removed
    refs = [(e.entity_id, reference_photos[e.entity_id]) for e in references if e.entity_id in reference_photos]
    refs = refs[:MAX_REFERENCES]
    if not refs:
        return {"status": "not_screened", "triggers_alert": False, "note": "no reference photos available"}
    reference_ids = {rid for rid, _ in refs}

    ctx = GuardContext(
        user_id=actor,
        tenant_id=TENANT,
        prompt=PROMPT,  # topic rail sees KYC vocabulary; no personal data is in the prompt
        role="analyst",
        action="summarize",
        model=router.claude_model,
        estimated_tokens=MAX_TOKENS + 1500,
        obo=OBOToken(actor, "llm-router", frozenset({"summarize"}), time.time() + 300),
    )
    content = build_content(customer_png, refs)

    def llm(system: str, _user_text: str) -> tuple[str, str]:
        with audit_span("llm.chat", case_id=case_id, actor=actor, model=router.claude_model, purpose="kyc_image"):
            result = router.chat(
                [{"role": "user", "content": content}], system=system, max_tokens=MAX_TOKENS
            )
            return result.text, result.provider

    pipeline = GuardrailPipeline(guard_state or GatewayState())
    try:
        outcome = pipeline.run(ctx, llm)
    except Exception as exc:  # provider failure with no fallback: never report a silent clear
        return {"status": "unavailable", "triggers_alert": False, "note": f"image check failed: {type(exc).__name__}"}

    if outcome.status != "allowed" or outcome.text is None:
        return {
            "status": "unavailable",
            "triggers_alert": False,
            "note": f"image check blocked by guardrail {outcome.blocked_by}",
        }

    answer = parse_answer(outcome.text, reference_ids)
    labels = list(outcome.labels) or [AI_LABEL]
    if answer["status"] == "match":
        entity = answer["entity_id"]
        return {
            "status": "match",
            "triggers_alert": True,
            "matches": [{"entity_id": entity, "confidence": round(answer["confidence"], 4), "match_type": "image"}],
            "note": f"{answer['reason']} · {' '.join(labels)}",
            "provider": outcome.provider,
        }
    return {
        "status": answer["status"],
        "triggers_alert": False,
        "matches": [],
        "note": f"{answer.get('reason', '')} · {' '.join(labels)}".strip(" ·"),
        "provider": outcome.provider,
    }
