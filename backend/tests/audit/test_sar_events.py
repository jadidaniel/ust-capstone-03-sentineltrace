"""SAR actions write exactly one audit event each, and roll back with the action (FR-AUD-04)."""

import uuid
from collections.abc import Callable

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.audit.models import AuditEvent
from app.modules.audit.repository import AuditEventRepository
from app.modules.audit.schemas import AuditEventType
from app.modules.audit.service import AuditWriter
from app.modules.sar.models import Approval, FilingRecord, SarDraft, SarVersion
from app.modules.sar.service import append_version, create_draft, record_approval, record_filing
from tests.persistence.conftest import Seed


class AuditWriteError(RuntimeError):
    pass


class FailingRecorder:
    """Stands in for a writer whose append fails. The action must not commit."""

    def record(self, **_: object) -> None:
        raise AuditWriteError("audit write failed")


def _run_action[T](session: Session, action: Callable[[], T]) -> T:
    """What the API layer does: commit on success, roll back on any error."""
    try:
        result = action()
        session.commit()
        return result
    except Exception:
        session.rollback()
        raise


def _chain(session: Session, tenant_id: uuid.UUID) -> list[AuditEvent]:
    return list(AuditEventRepository(session).list_chain(tenant_id))


def _only_new_event(session: Session, seed: Seed, event_type: str) -> AuditEvent:
    rows = _chain(session, seed.tenant_id)
    matching = [row for row in rows if row.event_type == event_type]
    assert len(matching) == 1, [row.event_type for row in rows]
    return matching[0]


def _assert_chain_verifies(session: Session, seed: Seed) -> None:
    result = AuditWriter(session).verify_chain(seed.tenant_id)
    assert result.ok is True, result


def test_draft_created_writes_one_event(session: Session, seed: Seed) -> None:
    draft = _run_action(
        session,
        lambda: create_draft(
            session,
            tenant_id=seed.tenant_id,
            case_id=seed.case_id,
            author_id=seed.author_id,
            audit=AuditWriter(session),
        ),
    )

    event = _only_new_event(session, seed, AuditEventType.SAR_DRAFT_CREATED.value)
    assert event.actor_id == seed.author_id
    assert event.case_id == seed.case_id
    assert event.payload_ref == f"sar_draft:{draft.id}"
    _assert_chain_verifies(session, seed)


def test_version_created_writes_one_event(session: Session, seed: Seed) -> None:
    version = _run_action(
        session,
        lambda: append_version(
            session,
            tenant_id=seed.tenant_id,
            draft_id=seed.draft_id,
            author_id=seed.author_id,
            content="Synthetic narrative version one.",
            audit=AuditWriter(session),
        ),
    )

    event = _only_new_event(session, seed, AuditEventType.SAR_VERSION_CREATED.value)
    assert event.actor_id == seed.author_id
    assert event.case_id == seed.case_id
    assert event.payload_ref == f"sar_version:{version.id}"
    _assert_chain_verifies(session, seed)


def _version_for_review(session: Session, seed: Seed) -> SarVersion:
    return _run_action(
        session,
        lambda: append_version(
            session,
            tenant_id=seed.tenant_id,
            draft_id=seed.draft_id,
            author_id=seed.author_id,
            content="Synthetic narrative for review.",
            audit=AuditWriter(session),
        ),
    )


@pytest.mark.parametrize(
    ("decision", "event_type"),
    [
        ("approved", AuditEventType.SAR_APPROVED),
        ("rejected", AuditEventType.SAR_REJECTED),
    ],
)
def test_approval_and_rejection_write_one_event(
    session: Session, seed: Seed, decision: str, event_type: AuditEventType
) -> None:
    version = _version_for_review(session, seed)

    approval = _run_action(
        session,
        lambda: record_approval(
            session,
            tenant_id=seed.tenant_id,
            version=version,
            approver_id=seed.approver_id,
            decision=decision,
            audit=AuditWriter(session),
        ),
    )

    event = _only_new_event(session, seed, event_type.value)
    assert event.actor_id == seed.approver_id
    assert event.case_id == seed.case_id
    assert event.payload_ref == f"sar_approval:{approval.id}"
    _assert_chain_verifies(session, seed)


def test_filing_writes_one_event(session: Session, seed: Seed) -> None:
    version = _version_for_review(session, seed)
    approval = _run_action(
        session,
        lambda: record_approval(
            session,
            tenant_id=seed.tenant_id,
            version=version,
            approver_id=seed.approver_id,
            decision="approved",
            audit=AuditWriter(session),
        ),
    )

    filing = _run_action(
        session,
        lambda: record_filing(
            session,
            tenant_id=seed.tenant_id,
            approval=approval,
            recorded_by_id=seed.approver_id,
            audit=AuditWriter(session),
        ),
    )

    event = _only_new_event(session, seed, AuditEventType.SAR_FILED.value)
    assert event.actor_id == seed.approver_id
    assert event.case_id == seed.case_id
    assert event.payload_ref == f"filing_record:{filing.id}"
    _assert_chain_verifies(session, seed)


def test_failed_audit_write_rolls_back_draft_creation(session: Session, seed: Seed) -> None:
    drafts_before = session.scalar(select(func.count()).select_from(SarDraft))

    with pytest.raises(AuditWriteError):
        _run_action(
            session,
            lambda: create_draft(
                session,
                tenant_id=seed.tenant_id,
                case_id=seed.case_id,
                author_id=seed.author_id,
                audit=FailingRecorder(),
            ),
        )

    assert session.scalar(select(func.count()).select_from(SarDraft)) == drafts_before
    assert _chain(session, seed.tenant_id) == []


def test_failed_audit_write_rolls_back_version_with_the_real_writer(
    session: Session, seed: Seed, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken_add(self: AuditEventRepository, event: AuditEvent) -> None:
        raise RuntimeError("audit store unavailable")

    monkeypatch.setattr(AuditEventRepository, "add", broken_add)
    versions_before = session.scalar(select(func.count()).select_from(SarVersion))

    with pytest.raises(RuntimeError, match="audit store unavailable"):
        _run_action(
            session,
            lambda: append_version(
                session,
                tenant_id=seed.tenant_id,
                draft_id=seed.draft_id,
                author_id=seed.author_id,
                content="Synthetic narrative that must not be saved.",
                audit=AuditWriter(session),
            ),
        )

    assert session.scalar(select(func.count()).select_from(SarVersion)) == versions_before
    assert session.scalar(select(func.count()).select_from(Approval)) == 0
    assert session.scalar(select(func.count()).select_from(FilingRecord)) == 0
    assert _chain(session, seed.tenant_id) == []
