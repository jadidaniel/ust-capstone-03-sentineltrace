"""Map IdP roles or groups to app roles (FR-SEC-02).

The mapping is configuration. A value that is not in the map grants nothing, and a map entry
that names an unknown app role is refused at start. The result only decides which roles a new
user is provisioned with: after that, roles are read from the database on every request.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from app.core.settings import SettingsError
from app.modules.identity.models import ROLE_VALUES

# Keycloak dev realm role names (infra/keycloak) to app roles.
DEFAULT_ROLE_MAP: dict[str, str] = {
    "analyst": "analyst",
    "officer": "compliance_officer",
    "admin": "admin",
    "auditor": "auditor",
}


def load_role_map(path: Path | None) -> dict[str, str]:
    if path is None:
        return dict(DEFAULT_ROLE_MAP)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise SettingsError("OIDC_ROLE_MAP_FILE must point to a readable JSON object") from None
    if not isinstance(raw, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in raw.items()
    ):
        raise SettingsError("OIDC_ROLE_MAP_FILE must be a JSON object of strings")
    unknown = sorted({v for v in raw.values() if v not in ROLE_VALUES})
    if unknown:
        raise SettingsError("OIDC_ROLE_MAP_FILE names a role that is not an app role")
    return dict(raw)


def _claim_values(claims: Mapping[str, Any], path: str) -> list[str]:
    node: Any = claims
    for part in path.split("."):
        if not isinstance(node, Mapping) or part not in node:
            # A claim name may itself contain dots, so try the whole name once.
            node = claims.get(path) if path in claims else None
            break
        node = node[part]
    if isinstance(node, str):
        return [node]
    if isinstance(node, list):
        return [item for item in node if isinstance(item, str)]
    return []


class RoleMapper:
    def __init__(self, mapping: Mapping[str, str], claim_path: str) -> None:
        self._mapping = dict(mapping)
        self._claim_path = claim_path

    def map(self, claims: Mapping[str, Any]) -> list[tuple[str, str]]:
        """Return ``(app_role, idp_value)`` pairs, one per app role, in a stable order."""
        found: dict[str, str] = {}
        for value in _claim_values(claims, self._claim_path):
            role = self._mapping.get(value.lstrip("/"))
            if role is not None and role in ROLE_VALUES:
                found.setdefault(role, value.lstrip("/"))
        return sorted(found.items())
