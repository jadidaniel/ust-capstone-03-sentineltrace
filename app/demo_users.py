"""Demo sign-in accounts for the mock issuer (never for production).

Accounts live in a SQLite database (default ``data/users.db``, override with ``USERS_DB``), created by
``scripts/make_demo_users.py``. Passwords are stored only as PBKDF2-SHA256 hashes. The role is NOT stored here: the API decides it from
``COMPLIANCE_OFFICERS``. A real deployment replaces ``POST /auth/login`` with an OIDC issuer.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import sqlite3
from pathlib import Path

ITERATIONS = 200_000
DEFAULT_DB = Path(__file__).resolve().parent.parent / "data" / "users.db"
SCHEMA = (
    "CREATE TABLE IF NOT EXISTS users ("
    "username TEXT PRIMARY KEY, display_name TEXT NOT NULL, password_hash TEXT NOT NULL)"
)


def hash_password(password: str, *, salt: bytes | None = None, iterations: int = ITERATIONS) -> str:
    salt = salt if salt is not None else secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    b64 = lambda b: base64.b64encode(b).decode("ascii")  # noqa: E731
    return f"pbkdf2_sha256${iterations}${b64(salt)}${b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, iters, salt, digest = stored.split("$")
        if scheme != "pbkdf2_sha256":
            return False
        expected = base64.b64decode(digest)
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), base64.b64decode(salt), int(iters))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


# Used to spend the same time when the user name is unknown, so timing does not reveal which names exist.
_DUMMY_HASH = hash_password("not-a-real-password", salt=b"0" * 16)


class DemoUsers:
    def __init__(self, db_path: str | Path | None = None):
        self.path = Path(db_path) if db_path else Path(os.getenv("USERS_DB", "").strip() or DEFAULT_DB)

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path)

    @classmethod
    def seed(cls, db_path: str | Path, accounts: list[tuple[str, str]], password: str) -> "DemoUsers":
        """(Re)create the accounts. ``accounts`` is a list of (username, display_name)."""
        with sqlite3.connect(db_path) as con:
            con.execute(SCHEMA)
            con.executemany(
                "INSERT OR REPLACE INTO users VALUES (?, ?, ?)",
                [(u, n, hash_password(password)) for u, n in accounts],
            )
        return cls(db_path)

    def usernames(self) -> set[str]:
        if not self.path.exists():
            return set()
        with self._connect() as con:
            return {r[0] for r in con.execute("SELECT username FROM users")}

    def authenticate(self, username: str, password: str) -> dict[str, str] | None:
        """Return ``{"username", "display_name"}`` on success, else None (never says which part was wrong)."""
        row = None
        if self.path.exists():
            with self._connect() as con:  # parameterised query: the name is never put into SQL text
                row = con.execute(
                    "SELECT username, display_name, password_hash FROM users WHERE username = ?", (username,)
                ).fetchone()
        ok = verify_password(password, row[2] if row else _DUMMY_HASH)
        if row is None or not ok:
            return None
        return {"username": row[0], "display_name": row[1]}
