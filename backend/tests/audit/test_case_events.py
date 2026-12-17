"""Case actions write one audit event each and refuse invalid moves (FR-CASE-02, FR-AUD-01)."""

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy.orm import Session

from app.modules.audit.repository import AuditEventRepository
from app.modules.audit.service import AuditWriter
from app.modules.cases.models import Alert, Case, CaseState
from app.modules.cases.service import (
    InvalidTransitionError,
    StaleCaseError,
    create_case,
    transition_case,
)
from tests.persistence.conftest import Seed


def _chain_types(session: Session, tenant_id: uuid.UUID) -> list[str]:
    return [row.event_type for row in AuditEventRepository(session).list_chain(tenant_id)]


def test_case_created_writes_one_event(session: Session, seed: Seed) -> None:
    alert = Alert(
        id=uuid.uuid4(),
        tenant_id=seed.tenant_id,
        account_id=seed.account_id,
        rule_version_id=uuid.uuid4(),
        observed_at=datetime(2026, 12, 2, 9, tzinfo=UTC),
    )
    session.add(alert)
    session.flush()

    case = create_case(
        session,
        tenant_id=seed.tenant_id,
        alert_id=alert.id,
        account_id=seed.account_id,
        actor_id=seed.author_id,
        audit=AuditWriter(session),
    )
    session.commit()

    rows = list(AuditEventRepository(session).list_chain(seed.tenant_id))
    assert [row.event_type for row in rows] == ["case.created"]
    assert rows[0].case_id == case.id
    assert rows[0].actor_id == seed.author_id
    assert rows[0].payload_ref == f"alert:{alert.id}"
    assert AuditWriter(session).verify_chain(seed.tenant_id).ok is True


def test_case_transition_writes_one_event(session: Session, seed: Seed) -> None:
    transition = transition_case(
        session,
        tenant_id=seed.tenant_id,
        case_id=seed.case_id,
        to_state=CaseState.OFFICER_REVIEW,
        actor_id=seed.author_id,
        expected_version=1,
        audit=AuditWriter(session),
    )
    session.commit()

    rows = list(AuditEventRepository(session).list_chain(seed.tenant_id))
    assert [row.event_type for row in rows] == ["case.transitioned"]
    assert rows[0].case_id == seed.case_id
    assert rows[0].actor_id == seed.author_id
    assert rows[0].payload_ref == f"case_transition:{transition.id}"
    assert AuditWriter(session).verify_chain(seed.tenant_id).ok is True

    case = session.get(Case, seed.case_id)
    assert case is not None
    assert case.state == CaseState.OFFICER_REVIEW.value
    assert case.version == 2


def test_invalid_transition_is_refused_without_audit_or_state_change(
    session: Session, seed: Seed
) -> None:
    with pytest.raises(InvalidTransitionError):
        transition_case(
            session,
            tenant_id=seed.tenant_id,
            case_id=seed.case_id,
            to_state=CaseState.CLOSED,
            actor_id=seed.author_id,
            expected_version=1,
            audit=AuditWriter(session),
        )
    session.rollback()

    case = session.get(Case, seed.case_id)
    assert case is not None
    assert case.state == CaseState.DRAFTING.value
    assert _chain_types(session, seed.tenant_id) == []


def test_stale_version_is_refused(session: Session, seed: Seed) -> None:
    with pytest.raises(StaleCaseError):
        transition_case(
            session,
            tenant_id=seed.tenant_id,
            case_id=seed.case_id,
            to_state=CaseState.OFFICER_REVIEW,
            actor_id=seed.author_id,
            expected_version=7,
            audit=AuditWriter(session),
        )
    session.rollback()

    assert _chain_types(session, seed.tenant_id) == []
