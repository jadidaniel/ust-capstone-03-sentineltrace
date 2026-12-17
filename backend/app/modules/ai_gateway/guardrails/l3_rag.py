"""L3 RAG and memory controls: P09 permission-aware retrieval, P10 policy sanitizer,
P11 memory-write validation and case erasure.

P09 is a request-phase check (see CHECKS). P10 and P11 are helpers that the
ingestion and persistence paths call directly; they are not per-request checks.

Controls never put raw account ids, prompts or policy text into exception text or notes.
"""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from collections.abc import Iterable, Mapping
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from app.modules.ai_gateway.guardrails.middleware import GuardrailViolation

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.modules.ai_gateway.guardrails.middleware import GatewayState, GuardContext

# --------------------------------------------------------------------------- P09
ACCOUNT_ID_RE = re.compile(r"\bACC-\d+\b")


@dataclass(frozen=True)
class AccountAssignments:
    """Maps investigator user_id -> frozenset of account ids they are assigned to."""

    mapping: Mapping[str, frozenset[str]] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Mapping[str, Iterable[str]]) -> AccountAssignments:
        return cls(
            {str(user): frozenset(str(a) for a in accounts) for user, accounts in data.items()}
        )

    @classmethod
    def from_json(cls, path: str | Path) -> AccountAssignments:
        """Load a JSON object of the form {"user_id": ["ACC-1234", ...]}."""
        with Path(path).open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            raise ValueError("account assignments JSON must be an object")
        return cls.from_dict(data)

    def accounts_for(self, user_id: str) -> frozenset[str]:
        return frozenset(self.mapping.get(user_id, frozenset()))

    def is_assigned(self, user_id: str, account_id: str) -> bool:
        return account_id in self.accounts_for(user_id)


def filter_ledger_rows(
    user_id: str,
    rows: Iterable[Mapping[str, object]],
    account_key: str,
    *,
    assignments: AccountAssignments,
) -> list[dict]:
    """Return only the rows whose ``account_key`` is assigned to ``user_id``.

    Fail-closed: a user with no assignments gets an empty list.
    """
    allowed = assignments.accounts_for(user_id)
    return [dict(r) for r in rows if r.get(account_key) in allowed]


def extract_account_ids(text: str) -> set[str]:
    return set(ACCOUNT_ID_RE.findall(text))


def check_account_access(
    user_id: str, requested: Iterable[str], assignments: AccountAssignments
) -> None:
    """Raise P09 if any requested account id is not assigned to ``user_id``."""
    denied = [a for a in requested if not assignments.is_assigned(user_id, a)]
    if denied:
        raise GuardrailViolation(
            "P09", f"request names {len(denied)} account(s) not assigned to user"
        )


# Module-level assignments used by the request-phase CHECK. Fail-closed default: no
# assignments, so any account id named in a prompt is denied until the lead configures it.
_ASSIGNMENTS: AccountAssignments = AccountAssignments()


def configure_assignments(assignments: AccountAssignments) -> None:
    global _ASSIGNMENTS
    _ASSIGNMENTS = assignments


def p09_permission_retrieval(ctx: GuardContext, st: GatewayState) -> None:
    """Request-phase P09: every account id named in the prompt must be assigned to the user."""
    check_account_access(ctx.user_id, extract_account_ids(ctx.prompt), _ASSIGNMENTS)


# --------------------------------------------------------------------------- P10
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_UNTERMINATED_COMMENT_RE = re.compile(r"<!--.*\Z", re.DOTALL)


def _has_control_chars(text: str) -> bool:
    return any(unicodedata.category(ch) == "Cc" and ch not in "\t\n\r" for ch in text)


def sanitize_policy_text(text: str) -> tuple[str, int]:
    """Strip hidden HTML comments from policy text before chunking.

    Returns ``(clean_text, removed_count)`` where ``removed_count`` is the number of
    comments removed. Comments are removed repeatedly until none remain, so nested
    constructs such as ``<!<!-- x -->-- y -->`` cannot survive. An unterminated
    ``<!--`` hides everything after it, so the remainder is removed too.

    Raises P10 if the text contains control characters (other than tab, LF, CR).
    """
    if _has_control_chars(text):
        raise GuardrailViolation("P10", "policy text contains control characters")
    removed = 0
    clean = text
    while True:
        clean, n = _HTML_COMMENT_RE.subn("", clean)
        if n == 0:
            break
        removed += n
    clean, tail = _UNTERMINATED_COMMENT_RE.subn("", clean)
    removed += tail
    return clean, removed


# --------------------------------------------------------------------------- P11
MEMORY_TABLE = "case_records"
_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {MEMORY_TABLE} (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
)
"""


def _connect(store_path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(store_path))
    conn.execute(_SCHEMA)
    return conn


class MemoryWriteGuard:
    """The MVP has no long-term memory. The only permitted write is an explicit,
    allowlisted, case-scoped write; every other write raises P11."""

    CASE_SCOPE = "case"

    def __init__(self, store_path: str | Path, allowed_keys: Iterable[str] = ()) -> None:
        self.store_path = Path(store_path)
        self.allowed_keys = frozenset(allowed_keys)

    def write(self, *, scope: str | None, case_id: str | None, key: str, value: str) -> None:
        if scope != self.CASE_SCOPE:
            raise GuardrailViolation("P11", "memory write is not case-scoped")
        if not case_id:
            raise GuardrailViolation("P11", "memory write has no case id")
        if key not in self.allowed_keys:
            raise GuardrailViolation("P11", "memory write key is not allowlisted")
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(_connect(self.store_path)) as conn, conn:
            conn.execute(
                f"INSERT INTO {MEMORY_TABLE} (case_id, key, value) VALUES (?, ?, ?)",  # noqa: S608  # table name is a module constant, values are bound
                (case_id, key, value),
            )


def erase_case(store_path: str | Path, case_id: str) -> int:
    """Delete every record for ``case_id`` from the case store. Returns the rows deleted.

    Refuses an empty case id so that a blank value can never wipe the whole store.
    """
    if not case_id:
        raise ValueError("case_id is required")
    with closing(_connect(store_path)) as conn, conn:
        cur = conn.execute(f"DELETE FROM {MEMORY_TABLE} WHERE case_id = ?", (case_id,))  # noqa: S608  # table name is a module constant, values are bound
        return cur.rowcount


# --------------------------------------------------------------------------- exports
CHECKS: list[tuple[int, str, str, object]] = [
    (9, "permission_aware_retrieval", "request", p09_permission_retrieval),
]
