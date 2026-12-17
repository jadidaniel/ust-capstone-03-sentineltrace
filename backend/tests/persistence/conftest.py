"""Persistence fixtures. The SQLite schema comes from the real Alembic revision, not create_all."""

import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.core.database import make_engine
from app.modules.cases.models import Alert, Case
from app.modules.identity.models import AppUser, Tenant
from app.modules.sar.models import SarDraft

BACKEND_ROOT = Path(__file__).resolve().parents[2]


def alembic_config(connection: Connection | None = None) -> Config:
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "migrations"))
    if connection is not None:
        config.attributes["connection"] = connection
    return config


def make_sqlite_memory_engine() -> Engine:
    return make_engine(
        "sqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )


@pytest.fixture
def sqlite_engine() -> Iterator[Engine]:
    """A fresh in-memory SQLite database at revision head."""
    engine = make_sqlite_memory_engine()
    with engine.begin() as connection:
        command.upgrade(alembic_config(connection), "head")
    yield engine
    engine.dispose()


@dataclass(frozen=True)
class Seed:
    tenant_id: uuid.UUID
    other_tenant_id: uuid.UUID
    author_id: uuid.UUID
    approver_id: uuid.UUID
    other_tenant_user_id: uuid.UUID
    account_id: uuid.UUID
    case_id: uuid.UUID
    draft_id: uuid.UUID


@pytest.fixture
def session(sqlite_engine: Engine) -> Iterator[Session]:
    with Session(sqlite_engine) as db_session:
        yield db_session


@pytest.fixture
def seed(session: Session) -> Seed:
    """Two tenants, three users, one case and one SAR draft written by ``author``."""
    tenant = Tenant(id=uuid.uuid4(), slug="tenant-alpha")
    other_tenant = Tenant(id=uuid.uuid4(), slug="tenant-beta")
    author = AppUser(id=uuid.uuid4(), tenant_id=tenant.id, external_subject="sub-analyst-001")
    approver = AppUser(id=uuid.uuid4(), tenant_id=tenant.id, external_subject="sub-officer-001")
    other_user = AppUser(
        id=uuid.uuid4(), tenant_id=other_tenant.id, external_subject="sub-analyst-901"
    )
    account_id = uuid.uuid4()
    alert = Alert(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        account_id=account_id,
        rule_version_id=uuid.uuid4(),
        observed_at=_utc(2026, 12, 1),
    )
    case = Case(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        alert_id=alert.id,
        account_id=account_id,
        state="Drafting",
        version=1,
    )
    draft = SarDraft(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        case_id=case.id,
        author_id=author.id,
        requires_compliance_hitl=True,
    )
    # Flush in dependency order: the models carry no ORM relationships, so the unit of
    # work cannot order these inserts by itself.
    session.add_all([tenant, other_tenant])
    session.flush()
    session.add_all([author, approver, other_user, alert])
    session.flush()
    session.add(case)
    session.flush()
    session.add(draft)
    session.commit()
    return Seed(
        tenant_id=tenant.id,
        other_tenant_id=other_tenant.id,
        author_id=author.id,
        approver_id=approver.id,
        other_tenant_user_id=other_user.id,
        account_id=account_id,
        case_id=case.id,
        draft_id=draft.id,
    )


def _utc(year: int, month: int, day: int) -> datetime:
    return datetime(year, month, day, 9, 0, tzinfo=UTC)
