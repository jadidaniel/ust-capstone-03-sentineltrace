"""PostgreSQL-only checks: append-only enforcement on audit_event and sar_version.

These need a disposable, empty PostgreSQL database in TEST_DATABASE_URL, for example
postgresql+psycopg://user:password@localhost:5432/sentinel_test. The tests run the
migration on it and do not drop anything. Without the variable they are skipped.
"""

import os
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from alembic import command
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.core.database import make_engine
from app.modules.audit.service import AuditWriter, append_event
from app.modules.cases.models import Alert, Case
from app.modules.identity.models import AppUser, Tenant
from app.modules.sar.models import SarDraft
from app.modules.sar.service import append_version
from tests.persistence.conftest import alembic_config

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.postgres,
    pytest.mark.skipif(
        not TEST_DATABASE_URL,
        reason="TEST_DATABASE_URL is not set; PostgreSQL-only checks are skipped",
    ),
]


@pytest.fixture
def pg_engine() -> Iterator[Engine]:
    assert TEST_DATABASE_URL is not None
    engine = make_engine(TEST_DATABASE_URL)
    with engine.begin() as connection:
        command.upgrade(alembic_config(connection), "head")
    yield engine
    engine.dispose()


@pytest.fixture
def pg_session(pg_engine: Engine) -> Iterator[Session]:
    with Session(pg_engine) as session:
        yield session
        session.rollback()


@pytest.fixture
def pg_seed(pg_session: Session) -> dict[str, uuid.UUID]:
    tenant = Tenant(id=uuid.uuid4(), slug=f"pg-{uuid.uuid4().hex[:12]}")
    author = AppUser(id=uuid.uuid4(), tenant_id=tenant.id, external_subject=f"sub-{uuid.uuid4()}")
    account = uuid.uuid4()
    alert = Alert(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        account_id=account,
        rule_version_id=uuid.uuid4(),
        observed_at=datetime(2026, 12, 1, tzinfo=UTC),
    )
    case = Case(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        alert_id=alert.id,
        account_id=account,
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
    pg_session.add_all([tenant, author, alert, case, draft])
    pg_session.flush()
    return {"tenant": tenant.id, "author": author.id, "draft": draft.id}


def test_hitl_check_constraint_is_enforced_on_postgres(
    pg_session: Session, pg_seed: dict[str, uuid.UUID]
) -> None:
    with pytest.raises(IntegrityError, match="ck_sar_draft_hitl_required"):
        pg_session.execute(
            text("UPDATE sar_draft SET requires_compliance_hitl = false WHERE id = :draft"),
            {"draft": pg_seed["draft"]},
        )


def test_audit_event_update_is_refused_on_postgres(
    pg_session: Session, pg_seed: dict[str, uuid.UUID]
) -> None:
    append_event(pg_session, tenant_id=pg_seed["tenant"], event_type="case.created")
    pg_session.flush()

    with pytest.raises(IntegrityError, match="audit_event is append-only"):
        pg_session.execute(text("UPDATE audit_event SET event_type = 'x.altered'"))


def test_audit_event_delete_is_refused_on_postgres(
    pg_session: Session, pg_seed: dict[str, uuid.UUID]
) -> None:
    append_event(pg_session, tenant_id=pg_seed["tenant"], event_type="case.created")
    pg_session.flush()

    with pytest.raises(IntegrityError, match="audit_event is append-only"):
        pg_session.execute(text("DELETE FROM audit_event"))


def test_audit_event_truncate_is_refused_on_postgres(pg_session: Session) -> None:
    with pytest.raises(DBAPIError, match="audit_event is append-only"):
        pg_session.execute(text("TRUNCATE audit_event"))


def test_sar_version_update_is_refused_on_postgres(
    pg_session: Session, pg_seed: dict[str, uuid.UUID]
) -> None:
    append_version(
        pg_session,
        tenant_id=pg_seed["tenant"],
        draft_id=pg_seed["draft"],
        author_id=pg_seed["author"],
        content="Synthetic narrative for the PostgreSQL check.",
        audit=AuditWriter(pg_session),
    )
    pg_session.flush()

    with pytest.raises(IntegrityError, match="sar_version is append-only"):
        pg_session.execute(text("UPDATE sar_version SET content = 'altered'"))
