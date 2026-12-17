# ruff: noqa: E501  (prototype style; see README)
"""L4 tool controls: P12 OBO per tool call, P13 policy-as-code, P15 MCP startup scan.

Pure Python, stdlib only. Exception text never carries tool names, user ids, prompts or tokens.

  * ``check_tool_call``   P12: each tool call needs a live OBO token for the same user, scoped ``tool:<name>``.
  * ``load_policy`` / ``evaluate``  P13: deny-overrides JSON policy (policies/tool_policy.json), default deny.
  * ``assert_mcp_startup``  P15: pinned launch lint, tool-description hashes, and no unscanned/unknown servers.

``CHECKS`` wires P12 and P13 as request-phase controls. P15 runs once at startup, not per request.
"""

from __future__ import annotations

import fnmatch
import json
import time
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.core.paths import repo_root
from app.modules.ai_gateway.guardrails import mcp_pins
from app.modules.ai_gateway.guardrails.middleware import (
    GatewayState,
    GuardContext,
    GuardrailViolation,
    OBOToken,
)

ROOT = repo_root()
DEFAULT_POLICY_PATH = ROOT / "policies" / "tool_policy.json"
_EFFECTS = frozenset({"allow", "deny"})


# --------------------------------------------------------------------------- P12 OBO per tool call
def tool_scope(tool_name: str) -> str:
    return f"tool:{tool_name}"


def check_tool_call(
    tool_name: str, token: OBOToken | None, user_id: str, now: float | None = None
) -> None:
    """Raise P12 unless ``token`` is live, belongs to ``user_id`` and carries ``tool:<tool_name>``."""
    if token is None:
        raise GuardrailViolation("P12", "tool call has no on-behalf-of token")
    current = time.time() if now is None else now
    if current >= token.expires_at:
        raise GuardrailViolation("P12", "tool call OBO token expired")
    if token.subject != user_id:
        raise GuardrailViolation("P12", "tool call OBO subject does not match user")
    if tool_scope(tool_name) not in token.scopes:
        raise GuardrailViolation("P12", "tool call OBO token lacks the tool scope")


def check_p12(ctx: GuardContext, st: GatewayState) -> None:
    for tool in ctx.tools:
        check_tool_call(tool, ctx.obo, ctx.user_id)


# --------------------------------------------------------------------------- P13 policy-as-code
@dataclass(frozen=True)
class Rule:
    rule_id: str
    effect: str
    roles: tuple[str, ...]
    actions: tuple[str, ...]
    resources: tuple[str, ...]


@dataclass(frozen=True)
class Policy:
    rules: tuple[Rule, ...]
    default_effect: str = "deny"


def _str_list(rule: dict[str, Any], key: str) -> tuple[str, ...]:
    values = rule.get(key)
    if (
        not isinstance(values, list)
        or not values
        or not all(isinstance(v, str) and v for v in values)
    ):
        raise ValueError(f"policy rule field '{key}' must be a non-empty list of strings")
    return tuple(values)


def load_policy(path: str | Path) -> Policy:
    """Parse and validate a policy file. Raises ValueError (or OSError) on any malformed input."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("version") != 1:
        raise ValueError("unsupported policy file version")
    if data.get("default_effect") != "deny":
        raise ValueError("policy default_effect must be 'deny'")
    raw_rules = data.get("rules")
    if not isinstance(raw_rules, list):
        raise ValueError("policy rules must be a list")
    rules = []
    for raw in raw_rules:
        if (
            not isinstance(raw, dict)
            or not isinstance(raw.get("id"), str)
            or raw.get("effect") not in _EFFECTS
        ):
            raise ValueError("policy rule needs a string id and effect allow|deny")
        rules.append(
            Rule(
                rule_id=raw["id"],
                effect=raw["effect"],
                roles=_str_list(raw, "roles"),
                actions=_str_list(raw, "actions"),
                resources=_str_list(raw, "resources"),
            )
        )
    return Policy(rules=tuple(rules))


@lru_cache(maxsize=1)
def default_policy() -> Policy:
    return load_policy(DEFAULT_POLICY_PATH)


def _matches(patterns: Iterable[str], value: str) -> bool:
    return any(fnmatch.fnmatchcase(value, p) for p in patterns)


def evaluate(role: str, action: str, resource: str, policy: Policy | None = None) -> str:
    """Return "allow" or "deny". Any matching deny wins; otherwise an allow is required; default deny."""
    if not all(isinstance(v, str) for v in (role, action, resource)):
        return "deny"
    active = policy or default_policy()
    matched = [
        r
        for r in active.rules
        if _matches(r.roles, role)
        and _matches(r.actions, action)
        and _matches(r.resources, resource)
    ]
    if any(r.effect == "deny" for r in matched):
        return "deny"
    if any(r.effect == "allow" for r in matched):
        return "allow"
    return active.default_effect


def enforce(role: str, action: str, resource: str, policy: Policy | None = None) -> None:
    """Raise P13 unless the policy allows ``action`` on ``resource`` for ``role``."""
    if evaluate(role, action, resource, policy) != "allow":
        raise GuardrailViolation("P13", "tool policy denies action for role")


def check_p13(ctx: GuardContext, st: GatewayState) -> None:
    for tool in ctx.tools:
        enforce(ctx.role, ctx.action, f"tool:{tool}")


# --------------------------------------------------------------------------- P15 MCP startup scan
def assert_mcp_startup(
    config_path: str | Path, lock_path: str | Path, tools_by_server: dict[str, list[dict[str, Any]]]
) -> None:
    """Raise P15 unless every configured MCP server is pinned and its tools match the lock exactly."""
    try:
        config = json.loads(Path(config_path).read_text(encoding="utf-8"))
        lock = mcp_pins.load_lock(lock_path)
    except (OSError, ValueError) as exc:
        raise GuardrailViolation(
            "P15", "MCP config or pin lock unreadable; failing closed"
        ) from exc
    servers = config.get("mcpServers") if isinstance(config, dict) else None
    if not isinstance(servers, dict) or not servers:
        raise GuardrailViolation("P15", "no MCP servers configured")

    problems = mcp_pins.lint_mcp_config(config)
    if problems:
        names = sorted({p.split(":", 1)[0] for p in problems})
        raise GuardrailViolation("P15", "unpinned MCP launch for: " + ", ".join(names))

    unknown = sorted(set(tools_by_server) - set(servers))
    if unknown:
        raise GuardrailViolation(
            "P15", "tools reported by unconfigured MCP server(s): " + ", ".join(unknown)
        )
    unscanned = sorted(set(servers) - set(tools_by_server))
    if unscanned:
        raise GuardrailViolation(
            "P15", "configured MCP server(s) not scanned: " + ", ".join(unscanned)
        )

    for server in sorted(servers):
        try:
            mcp_pins.verify_server(server, tools_by_server[server], lock)
        except mcp_pins.McpPinError as exc:
            raise GuardrailViolation("P15", str(exc)) from exc


# --------------------------------------------------------------------------- wiring
CHECKS = [
    (12, "OBO user-scoped token per tool call", "request", check_p12),
    (13, "tool policy-as-code (role x action x resource)", "request", check_p13),
]
