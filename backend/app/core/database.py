"""Shared persistence plumbing: declarative base, engine factory and URL resolution.

The database URL comes from settings (TECH_SPEC section 9). ``DATABASE_URL`` never
carries a password; when ``DATABASE_PASSWORD_FILE`` is set, the password is read
from that file and added to the URL in memory only.
"""

from collections.abc import Iterable
from typing import Any

from sqlalchemy import MetaData, create_engine, event
from sqlalchemy.engine import URL, Engine, make_url
from sqlalchemy.orm import DeclarativeBase

from app.core.settings import Settings, SettingsError

NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """Declarative base for every module's ORM models.

    Unique, check and foreign key constraints are named explicitly in the models and
    in the migration, so both sides agree on the constraint names.
    """

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def in_check(column: str, values: Iterable[str]) -> str:
    """Render ``column IN ('a', 'b')`` for a CHECK constraint.

    Only constants declared in code are passed here. Values never come from a request.
    """
    quoted = ", ".join("'" + value.replace("'", "''") + "'" for value in values)
    return f"{column} IN ({quoted})"


def database_url(settings: Settings) -> URL:
    """Return the configured URL with the password (if any) read from its secret file."""
    if settings.database_url is None:
        raise SettingsError("DATABASE_URL is not set")
    url = make_url(settings.database_url)
    if settings.database_password_file is not None:
        password = settings.secret("database_password").get_secret_value()
        url = url.set(password=password)
    return url


def make_engine(url: str | URL, **kwargs: Any) -> Engine:  # noqa: ANN401
    """Create an engine. SQLite connections get foreign key enforcement turned on."""
    engine = create_engine(url, pool_pre_ping=True, **kwargs)
    if engine.dialect.name == "sqlite":

        @event.listens_for(engine, "connect")
        def _enable_sqlite_foreign_keys(dbapi_connection: Any, _record: Any) -> None:  # noqa: ANN401
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    return engine
