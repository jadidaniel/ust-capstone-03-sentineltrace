"""Logic for the Claude Code PreToolUse / PostToolUse hooks (scripts/*.py are thin wrappers).

Claude Code only blocks a tool call on exit code 2; any other non-zero code lets it proceed.
So every entry point here fails closed: an unexpected error returns exit code 2, never 1.

PreToolUse  (mask_pci_pii): deny when a tool input holds a card number, IBAN, Aadhaar, SSN or
            secret, and hand back a masked copy so the call can be retried safely.
PostToolUse (audit_tool_call): write an OTel audit span (case ID, actor) and warn Claude if the
            tool result still carried unmasked identifiers. Never logs the values themselves.
"""

from __future__ import annotations

import json
import os
from typing import Any, Mapping

from app.guardrails.sql_guard import SqlGuardError, check_read_query
from app.guardrails.middleware import _scrub_card_gov, _scrub_secrets

BLOCK = 2
OK = 0
MAX_PREVIEW_CHARS = 600


def mask_value(value: Any) -> tuple[Any, int]:
    """Recursively mask identifiers in strings. Returns (masked copy, number of redactions)."""
    if isinstance(value, str):
        masked, n1 = _scrub_card_gov(value)
        masked, n2 = _scrub_secrets(masked)
        return masked, n1 + n2
    if isinstance(value, list):
        pairs = [mask_value(v) for v in value]
        return [p[0] for p in pairs], sum(p[1] for p in pairs)
    if isinstance(value, dict):
        pairs = {k: mask_value(v) for k, v in value.items()}
        return {k: p[0] for k, p in pairs.items()}, sum(p[1] for p in pairs.values())
    return value, 0


def pre_tool_use(stdin_text: str) -> tuple[int, str]:
    """Returns (exit code, stderr text)."""
    try:
        payload = json.loads(stdin_text)
        tool = str(payload.get("tool_name", "unknown"))
        tool_input = payload.get("tool_input") or {}
        if tool.endswith("read_query"):
            try:
                check_read_query(tool_input.get("query") if isinstance(tool_input, dict) else None)
            except SqlGuardError as exc:
                return BLOCK, f"sql_guard: blocked {tool}: {exc}"
        masked, count = mask_value(tool_input)
        if count == 0:
            return OK, ""
        preview = json.dumps(masked, ensure_ascii=False)[:MAX_PREVIEW_CHARS]
        return BLOCK, (
            f"mask_pci_pii: blocked {tool}: its input contains {count} unmasked sensitive "
            f"identifier(s) (card, IBAN, Aadhaar, SSN or secret). Retry with masked values. "
            f"Masked input: {preview}"
        )
    except Exception as exc:  # fail closed
        return BLOCK, f"mask_pci_pii: hook failed closed ({type(exc).__name__}); tool call blocked"


def _case_and_actor(payload: Mapping[str, Any], env: Mapping[str, str]) -> tuple[str, str]:
    case_id = env.get("SENTINEL_CASE_ID") or f"session-{str(payload.get('session_id', 'unknown'))[:12]}"
    actor = env.get("SENTINEL_ACTOR") or "claude-code-session"
    return case_id, actor


def post_tool_use(stdin_text: str, env: Mapping[str, str] | None = None) -> tuple[int, str]:
    """Returns (exit code, stderr text). Audit span first, then the leak check."""
    env = os.environ if env is None else env
    try:
        from app.audit import audit_span, configure_from_env, reset_tracing

        payload = json.loads(stdin_text)
        case_id, actor = _case_and_actor(payload, env)
        _, leaked = mask_value(payload.get("tool_response"))

        configure_from_env(env)
        try:
            with audit_span(
                "hook.tool_call",
                case_id=case_id,
                actor=actor,
                tool=str(payload.get("tool_name", "unknown")),
                hook_event="PostToolUse",
                unmasked_in_output=leaked,
            ):
                pass
        finally:
            reset_tracing()

        if leaked:
            return BLOCK, (
                f"audit_tool_call: {payload.get('tool_name', 'tool')} output contained {leaked} unmasked "
                f"sensitive identifier(s). Do not repeat them; report the leak and use masked values."
            )
        return OK, ""
    except Exception as exc:  # fail closed
        return BLOCK, f"audit_tool_call: hook failed closed ({type(exc).__name__})"
