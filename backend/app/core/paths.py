"""Repository root lookup for the policy files (``policies/``) and ``.mcp.json``.

The prototype computed its root as ``parent.parent.parent`` of the guardrail module. The
production package is nested deeper (``backend/app/modules/ai_gateway/guardrails``), so that
arithmetic no longer points at the repository root. ``repo_root()`` replaces it:

  * ``POLICY_ROOT`` (environment variable) wins when it is set. Deployments and tests use it.
  * Otherwise the search walks up from this file and returns the first directory that holds
    both ``policies/`` and ``.mcp.json``.

It never reads the file system beyond these two checks, and it raises ``RuntimeError`` without
echoing any path value when neither source gives a root.
"""

from __future__ import annotations

import os
from pathlib import Path

POLICY_ROOT_ENV = "POLICY_ROOT"


def repo_root() -> Path:
    override = os.environ.get(POLICY_ROOT_ENV)
    if override:
        return Path(override).resolve()
    here = Path(__file__).resolve()
    for candidate in here.parents:
        if (candidate / "policies").is_dir() and (candidate / ".mcp.json").is_file():
            return candidate
    raise RuntimeError(
        f"repository root not found: no ancestor holds policies/ and .mcp.json "
        f"(set {POLICY_ROOT_ENV} to override)"
    )
