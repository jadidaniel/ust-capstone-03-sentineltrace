# ruff: noqa: E501  (prototype style; see README)
"""MCP pinning and tool-description scan (guardrail #15).

Two checks, both fail closed:
  * ``lint_mcp_config`` - every server in .mcp.json is launched from an exactly pinned package.
  * ``verify_server``   - the tool descriptions a server reports hash to the values recorded in
    policies/mcp_tool_hashes.json, so a changed (possibly poisoned) description blocks startup.

CLI:  python -m app.modules.ai_gateway.guardrails.mcp_pins lint [.mcp.json]
      python -m app.modules.ai_gateway.guardrails.mcp_pins pin    <server> <tools.json>   (record hashes)
      python -m app.modules.ai_gateway.guardrails.mcp_pins verify <server> <tools.json>   (exit 1 on any change)
``tools.json`` is the ``tools/list`` result: ``{"tools": [...]}`` or a bare list.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

from app.core.paths import repo_root

ROOT = repo_root()
LOCK_PATH = ROOT / "policies" / "mcp_tool_hashes.json"
MCP_CONFIG_PATH = ROOT / ".mcp.json"

_PINNED_SPEC = re.compile(
    r"^(?:@[A-Za-z0-9._-]+/)?[A-Za-z0-9._-]+@\d+\.\d+\.\d+(?:\.\d+)*(?:-[A-Za-z0-9.]+)?$"
)
_LAUNCHERS = {"npx", "uvx"}


class McpPinError(Exception):
    pass


def tool_fingerprint(tool: dict[str, Any]) -> str:
    canonical = json.dumps(
        {
            "name": tool.get("name", ""),
            "description": tool.get("description", ""),
            "inputSchema": tool.get("inputSchema", {}),
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def fingerprints(tools: list[dict[str, Any]]) -> dict[str, str]:
    return {t["name"]: tool_fingerprint(t) for t in tools}


def load_tools(path: str | Path) -> list[dict[str, Any]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    tools = data["tools"] if isinstance(data, dict) else data
    if not isinstance(tools, list) or not all(isinstance(t, dict) and "name" in t for t in tools):
        raise McpPinError("tools file must be a tools/list result")
    return tools


def load_lock(path: str | Path | None = None) -> dict[str, dict[str, str]]:
    return json.loads(Path(path or LOCK_PATH).read_text(encoding="utf-8")).get("servers", {})


def save_lock(servers: dict[str, dict[str, str]], path: str | Path | None = None) -> None:
    Path(path or LOCK_PATH).write_text(
        json.dumps({"servers": servers}, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def verify_server(
    server: str, tools: list[dict[str, Any]], lock: dict[str, dict[str, str]]
) -> None:
    """Raise McpPinError unless the server's tools exactly match the pinned fingerprints."""
    if server not in lock:
        raise McpPinError(
            f"server '{server}' has no pinned tool hashes (run the pin command first)"
        )
    pinned, current = lock[server], fingerprints(tools)
    problems = [
        f"changed: {n}" for n in sorted(pinned.keys() & current.keys()) if pinned[n] != current[n]
    ]
    problems += [f"new tool: {n}" for n in sorted(current.keys() - pinned.keys())]
    problems += [f"missing tool: {n}" for n in sorted(pinned.keys() - current.keys())]
    if problems:
        raise McpPinError(
            f"server '{server}' tool descriptions differ from the pinned hashes: "
            + "; ".join(problems)
        )


def lint_mcp_config(config: dict[str, Any]) -> list[str]:
    """Problems that make a server launch unpinned (empty list means every server is pinned)."""
    servers = config.get("mcpServers")
    if not isinstance(servers, dict) or not servers:
        return ["no mcpServers defined"]
    problems: list[str] = []
    for name, entry in servers.items():
        if "url" in entry:
            problems.append(f"{name}: remote servers cannot be version-pinned")
            continue
        command = entry.get("command", "")
        if command not in _LAUNCHERS:
            problems.append(f"{name}: launcher '{command}' is not npx or uvx")
            continue
        spec = next((a for a in entry.get("args", []) if not a.startswith("-")), "")
        if not _PINNED_SPEC.match(spec):
            problems.append(
                f"{name}: package '{spec}' is not pinned to an exact version (name@x.y.z)"
            )
    return problems


def _main(argv: list[str]) -> int:
    try:
        cmd = argv[0] if argv else ""
        if cmd == "lint":
            path = Path(argv[1]) if len(argv) > 1 else MCP_CONFIG_PATH
            problems = lint_mcp_config(json.loads(path.read_text(encoding="utf-8")))
            print("\n".join(problems) if problems else "all MCP servers pinned")
            return 1 if problems else 0
        if cmd in {"pin", "verify"} and len(argv) == 3:
            server, tools = argv[1], load_tools(argv[2])
            lock = load_lock() if LOCK_PATH.exists() else {}
            if cmd == "pin":
                lock[server] = fingerprints(tools)
                save_lock(lock)
                print(f"pinned {len(tools)} tool(s) for {server}")
            else:
                verify_server(server, tools, lock)
                print(f"{server}: tool descriptions match the pinned hashes")
            return 0
        print(__doc__, file=sys.stderr)
        return 2
    except (McpPinError, OSError, ValueError, KeyError) as exc:
        print(f"mcp_pins: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
