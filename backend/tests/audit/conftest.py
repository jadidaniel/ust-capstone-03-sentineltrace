"""Audit test fixtures. The SQLite schema, session and seed come from the persistence suite.

Importing the names makes pytest register them here. The fixtures run the real Alembic
revision on an in-memory SQLite database, so the audit tables are the migrated ones.
"""

from tests.persistence.conftest import (  # noqa: F401
    Seed,
    seed,
    session,
    sqlite_engine,
)
