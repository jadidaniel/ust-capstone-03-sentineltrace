"""Alembic environment for the SentinelTrace schema (DEPLOYMENT section 4).

The URL comes from app.core.settings. A caller (the test suite) may instead pass an open
connection in ``config.attributes["connection"]``.

``-x app_role=<name>`` on the command line names the application role. The first
migration revokes UPDATE, DELETE and TRUNCATE on audit_event from that role.
"""

from alembic import context
from sqlalchemy import Connection

# Importing each module's models registers its tables on Base.metadata.
import app.modules.ai_gateway.models
import app.modules.audit.models
import app.modules.cases.models
import app.modules.detection.models
import app.modules.identity.models
import app.modules.ingestion.models
import app.modules.kyc.models
import app.modules.sar.models
import app.modules.screening.models  # noqa: F401
from app.core.database import Base, database_url, make_engine
from app.core.settings import Settings

target_metadata = Base.metadata


def _run_with_connection(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    supplied = context.config.attributes.get("connection")
    if supplied is not None:
        _run_with_connection(supplied)
        return

    engine = make_engine(database_url(Settings()))
    try:
        with engine.begin() as connection:
            _run_with_connection(connection)
    finally:
        engine.dispose()


if context.is_offline_mode():
    raise SystemExit("Offline (SQL script) mode is not supported; run against a database.")

run_migrations_online()
