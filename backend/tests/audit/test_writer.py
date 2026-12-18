"""AuditWriter: closed event types, ID-only payload refs, fail-closed append, chain check."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.modules.audit.models import AuditEvent
from app.modules.audit.repository import AuditEventRepository
from app.modules.audit.schemas import AuditEventType
from app.modules.audit.service import AuditWriter
from app.modules.audit.service.chain import AuditRuleError
from tests.persistence.conftest import Seed

EXPECTED_EVENT_TYPES = {
    "sar.draft_created",
    "sar.version_created",
    "sar.approved",
    "sar.rejected",
    "sar.filed",
    "case.created",
    "case.transitioned",
    "case.erased",
    "case.assigned",
    "case.closed",
    "case.comment_added",
    "case.attachment_added",
    "case.sla_breached",
    "screening.list_loaded",
    "screening.hit_dispositioned",
    "screening.true_match_approved",
    "access.denied",
    "sign_in",
    "sign_in_failed",
    "sign_out",
    "admin.changed",
    "kyc.application_created",
    "kyc.attestation_recorded",
    "kyc.decision_recorded",
    "kyc.decision_approved",
    "kyc.review_completed",
    "kyc.legal_hold_changed",
    "kyc.erased",
    "ingestion.batch_loaded",
    "detection.run_completed",
    "detection.alert_raised",
    "detection.alert_merged",
    "detection.rule_version_created",
    "detection.rule_version_activated",
}


def _chain(session: Session, tenant_id: uuid.UUID) -> list[AuditEvent]:
    return list(AuditEventRepository(session).list_chain(tenant_id))


def _write(writer: AuditWriter, seed: Seed, **overrides: object) -> None:
    values: dict[str, object] = {
        "tenant_id": seed.tenant_id,
        "actor_id": seed.author_id,
        "case_id": seed.case_id,
        "event_type": AuditEventType.SAR_DRAFT_CREATED,
        "payload_refs": (f"sar_draft:{uuid.UUID(int=7)}",),
    }
    values.update(overrides)
    writer.record(**values)  # type: ignore[arg-type]


def test_event_type_list_is_the_closed_set() -> None:
    assert {member.value for member in AuditEventType} == EXPECTED_EVENT_TYPES


def test_record_writes_one_row_with_actor_case_tenant_and_ref(session: Session, seed: Seed) -> None:
    writer = AuditWriter(session)
    _write(writer, seed, event_type=AuditEventType.CASE_CREATED)
    session.commit()

    rows = _chain(session, seed.tenant_id)
    assert len(rows) == 1
    assert rows[0].event_type == "case.created"
    assert rows[0].actor_id == seed.author_id
    assert rows[0].case_id == seed.case_id
    assert rows[0].tenant_id == seed.tenant_id
    assert rows[0].sequence_no == 1


@pytest.mark.parametrize("member", list(AuditEventType), ids=lambda member: member.value)
def test_every_closed_event_type_is_accepted(
    session: Session, seed: Seed, member: AuditEventType
) -> None:
    _write(AuditWriter(session), seed, event_type=member, payload_refs=())
    session.commit()

    assert _chain(session, seed.tenant_id)[-1].event_type == member.value


@pytest.mark.parametrize(
    "bad_type",
    [
        "case.opened",
        "admin.change",
        "sign_in.success",
        "sar.draft_created ",
        "Customer asked for a wire",
    ],
)
def test_unknown_event_type_is_refused_and_not_echoed(
    session: Session, seed: Seed, bad_type: str
) -> None:
    with pytest.raises(AuditRuleError, match="event_type") as info:
        _write(AuditWriter(session), seed, event_type=bad_type)  # type: ignore[arg-type]

    assert bad_type not in str(info.value)
    assert _chain(session, seed.tenant_id) == []


@pytest.mark.parametrize(
    "bad_ref",
    [
        "Customer Jane Example asked about the wire transfer",
        "4111111111111111",
        "card:4111 1111 1111 1111",
        "txn:TXN-0001",
        "sar_draft:not-a-uuid",
    ],
)
def test_payload_ref_refuses_narrative_and_card_shapes_without_echo(
    session: Session, seed: Seed, bad_ref: str
) -> None:
    with pytest.raises(AuditRuleError, match="payload_ref") as info:
        _write(AuditWriter(session), seed, payload_refs=(bad_ref,))

    assert bad_ref not in str(info.value)
    assert _chain(session, seed.tenant_id) == []


def test_payload_refs_must_be_strings(session: Session, seed: Seed) -> None:
    with pytest.raises(AuditRuleError, match="payload_ref must be a string"):
        _write(AuditWriter(session), seed, payload_refs=(12345,))

    assert _chain(session, seed.tenant_id) == []


def test_more_than_one_payload_ref_is_refused(session: Session, seed: Seed) -> None:
    refs = (f"sar_draft:{uuid.UUID(int=1)}", f"sar_version:{uuid.UUID(int=2)}")

    with pytest.raises(AuditRuleError, match="at most one payload_ref"):
        _write(AuditWriter(session), seed, payload_refs=refs)

    assert _chain(session, seed.tenant_id) == []


def test_failed_append_propagates_and_writes_nothing(
    session: Session, seed: Seed, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken_add(self: AuditEventRepository, event: AuditEvent) -> None:
        raise RuntimeError("audit store unavailable")

    monkeypatch.setattr(AuditEventRepository, "add", broken_add)

    with pytest.raises(RuntimeError, match="audit store unavailable"):
        _write(AuditWriter(session), seed)

    session.rollback()
    assert _chain(session, seed.tenant_id) == []


def test_untouched_chain_verifies(session: Session, seed: Seed) -> None:
    writer = AuditWriter(session)
    assert writer.verify_chain(seed.tenant_id).ok is True  # empty chain

    for index in range(3):
        _write(writer, seed, payload_refs=(f"sar_draft:{uuid.UUID(int=index + 1)}",))
    session.commit()

    result = writer.verify_chain(seed.tenant_id)
    assert result.ok is True
    assert result.first_bad_sequence_no is None


def test_changed_row_is_reported_at_its_sequence_number(session: Session, seed: Seed) -> None:
    writer = AuditWriter(session)
    for index in range(3):
        _write(writer, seed, payload_refs=(f"sar_draft:{uuid.UUID(int=index + 1)}",))
    session.commit()

    # The append-only trigger refuses the change; simulate a database user who dropped it.
    session.execute(text("DROP TRIGGER audit_event_no_update"))
    session.execute(
        text(
            "UPDATE audit_event SET payload_ref = :ref "
            "WHERE tenant_id = :tenant AND sequence_no = 2"
        ),
        {"ref": f"sar_draft:{uuid.UUID(int=99)}", "tenant": seed.tenant_id.hex},
    )
    session.commit()

    result = writer.verify_chain(seed.tenant_id)
    assert result.ok is False
    assert result.first_bad_sequence_no == 2
    assert result.reason == "hash does not match row"
