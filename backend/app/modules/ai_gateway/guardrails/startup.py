# ruff: noqa: N818  (prototype style; see README)
"""Startup checks: P03 private endpoints and P15 MCP tool-description scan.

``run_startup_checks()`` is the single entry point. Enforcement is configurable through
``STARTUP_GUARDS`` (``enforce`` or ``warn``; default ``warn`` so the API still starts in dev).
In enforce mode any failing check raises ``StartupChecksFailed``; in warn mode the failures are
logged (check names and reasons only, never secrets) and returned in the result.
Nothing here starts an MCP server: tool lists come from the caller, and a server without pinned
hashes is reported as ``unpinned``, never as a pass.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from app.modules.ai_gateway.guardrails import l1_gateway, l4_tool, mcp_pins
from app.modules.ai_gateway.guardrails.middleware import GuardrailViolation

log = logging.getLogger(__name__)

ENFORCE_ENV = "STARTUP_GUARDS"
DEFAULT_CLAUDE_BASE_URL = "https://api.anthropic.com"
DEFAULT_OLLAMA_URL = "http://localhost:11434"


@dataclass(frozen=True)
class StartupCheck:
    control: str  # "P03" or "P15"
    name: str
    status: str  # "ok", "failed", "unpinned" or "not_scanned"
    detail: str

    @property
    def ok(self) -> bool:
        return self.status == "ok"


@dataclass(frozen=True)
class StartupResult:
    enforce: bool
    checks: tuple[StartupCheck, ...] = field(default_factory=tuple)

    @property
    def ok(self) -> bool:
        return all(c.ok for c in self.checks)

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "enforce": self.enforce,
            "checks": [
                {"control": c.control, "name": c.name, "status": c.status, "detail": c.detail}
                for c in self.checks
            ],
        }


class StartupChecksFailed(RuntimeError):
    def __init__(self, result: StartupResult) -> None:
        self.result = result
        failed = ", ".join(f"{c.control}:{c.status}" for c in result.checks if not c.ok)
        super().__init__(f"startup guardrail checks failed ({failed})")


def check_private_endpoints(env: Mapping[str, str] | None = None) -> StartupCheck:
    """P03: Claude host allowlisted over https, Ollama on a private/internal host."""
    env = os.environ if env is None else env
    claude = (env.get("ANTHROPIC_BASE_URL") or DEFAULT_CLAUDE_BASE_URL).rstrip("/")
    ollama = env.get("OLLAMA_BASE_URL") or DEFAULT_OLLAMA_URL
    try:
        l1_gateway.assert_private_endpoints(claude, ollama)
    except GuardrailViolation as exc:
        return StartupCheck("P03", "private endpoints", "failed", str(exc))
    return StartupCheck("P03", "private endpoints", "ok", "Claude host allowlisted, Ollama private")


def check_mcp_startup(
    tools_by_server: dict[str, list[dict[str, Any]]] | None = None,
    *,
    config_path: str | Path | None = None,
    lock_path: str | Path | None = None,
) -> StartupCheck:
    """P15: pins in .mcp.json plus tool-description hashes.

    Without ``tools_by_server`` (servers are not launched here) the check can only verify that
    hashes are pinned for every configured server; it then reports ``not_scanned``, not ``ok``.
    """
    config_path = Path(config_path or mcp_pins.MCP_CONFIG_PATH)
    lock_path = Path(lock_path or mcp_pins.LOCK_PATH)
    if tools_by_server is not None:
        try:
            l4_tool.assert_mcp_startup(config_path, lock_path, tools_by_server)
        except GuardrailViolation as exc:
            return StartupCheck("P15", "MCP tool scan", "failed", str(exc))
        return StartupCheck("P15", "MCP tool scan", "ok", "tool descriptions match pinned hashes")
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
        lock = mcp_pins.load_lock(lock_path)
    except (OSError, ValueError):
        return StartupCheck("P15", "MCP tool scan", "failed", "MCP config or pin lock unreadable")
    problems = mcp_pins.lint_mcp_config(config)
    if problems:
        return StartupCheck("P15", "MCP tool scan", "failed", "; ".join(problems))
    missing = sorted(set(config["mcpServers"]) - set(lock))
    if missing:
        return StartupCheck(
            "P15",
            "MCP tool scan",
            "unpinned",
            "no pinned tool hashes for: " + ", ".join(missing) + " (see mcp_pins pin)",
        )
    return StartupCheck(
        "P15",
        "MCP tool scan",
        "not_scanned",
        "hashes pinned but servers were not launched, so descriptions were not compared",
    )


def _enforce_from_env(env: Mapping[str, str]) -> bool:
    return (env.get(ENFORCE_ENV) or "warn").strip().lower() == "enforce"


def run_startup_checks(
    *,
    env: Mapping[str, str] | None = None,
    enforce: bool | None = None,
    tools_by_server: dict[str, list[dict[str, Any]]] | None = None,
    config_path: str | Path | None = None,
    lock_path: str | Path | None = None,
) -> StartupResult:
    """Run the P03 and P15 startup checks and return a structured result.

    Raises ``StartupChecksFailed`` only when enforcement is on and a check is not ``ok``.
    """
    if env is None:
        load_dotenv()
        env = os.environ
    enforcing = _enforce_from_env(env) if enforce is None else enforce
    result = StartupResult(
        enforce=enforcing,
        checks=(
            check_private_endpoints(env),
            check_mcp_startup(tools_by_server, config_path=config_path, lock_path=lock_path),
        ),
    )
    for c in result.checks:
        if not c.ok:
            log.warning(
                "startup check %s %s: %s (%s)",
                c.control,
                c.status,
                c.detail,
                "enforced" if enforcing else "warn only",
            )
    if enforcing and not result.ok:
        raise StartupChecksFailed(result)
    return result
