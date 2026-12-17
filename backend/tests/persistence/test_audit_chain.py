"""Audit hash chain: computation in code, append through the service, tamper detection."""

import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.modules.audit.models import AuditEvent
from app.modules.audit.service import append_event, verify_tenant_chain
from app.modules.audit.service.chain import (
    GENESIS_HASH,
    AuditRuleError,
    ChainRecord,
    build_record,
    canonical_time,
    compute_hash,
    verify_chain,
)
from tests.persistence.conftest import Seed

KNOWN_TENANT = uuid.UUID("11111111-2222-4333-8444-555555555555")
KNOWN_CASE = uuid.UUID("66666666-7777-4888-8999-aaaaaaaaaaaa")
KNOWN_TIME = datetime(2026, 12, 1, 9, 30, 15, 123456, tzinfo=UTC)
KNOWN_REF = "sar_version:bbbbbbbb-cccc-4ddd-8eee-ffffffffffff"
# Known-answer vector. The canonical JSON is:
# {"actor_id":null,"case_id":"6666...","event_type":"sar.version_created",
#  "occurred_at":"2026-12-01T09:30:15.123456+00:00","payload_ref":"sar_version:bbbb...",
#  "prev_hash":"000...0","sequence_no":1,"tenant_id":"1111..."}
# Any change to the canonical form or the hashed fields breaks this test on purpose.
KNOWN_ANSWER = "5018e1ad43d846c7f3aae3421ea18eeefe819c3149ce86099f62c11e10f6f102"


def _record(**overrides: object) -> ChainRecord:
    values: dict[str, object] = {
        "tenant_id": KNOWN_TENANT,
        "sequence_no": 1,
        "prev_hash": GENESIS_HASH,
        "event_type": "sar.version_created",
        "occurred_at": KNOWN_TIME,
        "actor_id": None,
        "case_id": KNOWN_CASE,
        "payload_ref": KNOWN_REF,
    }
    values.update(overrides)
    return build_record(**values)  # type: ignore[arg-type]


def test_known_answer_vector() -> None:
    assert _record().hash == KNOWN_ANSWER


def test_hash_is_sha256_of_the_row_and_changes_with_any_field() -> None:
    base = _record()
    changed = [
        replace(base, sequence_no=2),
        replace(base, event_type="sar.version_created.v2"),
        replace(base, payload_ref="sar_version:bbbbbbbb-cccc-4ddd-8eee-000000000000"),
        replace(base, prev_hash="1" * 64),
        replace(base, occurred_at=KNOWN_TIME + timedelta(microseconds=1)),
        replace(base, case_id=None),
        replace(base, actor_id=uuid.uuid4()),
    ]
    hashes = {compute_hash(record) for record in changed}

    assert base.hash not in hashes
    assert len(hashes) == len(changed)


def test_naive_and_utc_times_hash_the_same() -> None:
    naive = KNOWN_TIME.replace(tzinfo=None)

    assert canonical_time(naive) == canonical_time(KNOWN_TIME)
    assert _record(occurred_at=naive).hash == _record().hash


def test_offset_times_are_normalised_to_utc() -> None:
    cet = timezone(timedelta(hours=1))
    local = KNOWN_TIME.astimezone(cet)

    assert canonical_time(local) == canonical_time(KNOWN_TIME)


@pytest.mark.parametrize(
    "bad_ref",
    [
        "Customer Jane Example asked about the wire",
        "card:4111111111111111",
        "txn:TXN-0001",
        "sar_version:not-a-uuid",
        "SAR_VERSION:bbbbbbbb-cccc-4ddd-8eee-ffffffffffff",
    ],
)
def test_payload_ref_carries_ids_only(bad_ref: str) -> None:
    with pytest.raises(AuditRuleError, match="payload_ref") as info:
        _record(payload_ref=bad_ref)

    assert bad_ref not in str(info.value)


@pytest.mark.parametrize("bad_type", ["Case Opened", "case-opened", "1st", "x" * 70])
def test_event_type_must_be_a_plain_code(bad_type: str) -> None:
    with pytest.raises(AuditRuleError, match="event_type"):
        _record(event_type=bad_type)


def test_first_event_links_to_genesis(session: Session, seed: Seed) -> None:
    event = append_event(session, tenant_id=seed.tenant_id, event_type="case.created")

    assert event.sequence_no == 1
    assert event.prev_hash == GENESIS_HASH


def test_chain_links_each_event_to_the_previous_hash(session: Session, seed: Seed) -> None:
    events = [
        append_event(
            session,
            tenant_id=seed.tenant_id,
            event_type="case.transitioned",
            actor_id=seed.author_id,
            case_id=seed.case_id,
            payload_ref=f"sar_version:{uuid.uuid4()}",
            occurred_at=KNOWN_TIME + timedelta(minutes=index),
        )
        for index in range(3)
    ]
    session.commit()

    assert [event.sequence_no for event in events] == [1, 2, 3]
    assert events[1].prev_hash == events[0].hash
    assert events[2].prev_hash == events[1].hash
    assert verify_tenant_chain(session, seed.tenant_id).ok is True


def test_each_tenant_has_its_own_chain(session: Session, seed: Seed) -> None:
    append_event(session, tenant_id=seed.tenant_id, event_type="admin.changed")
    other = append_event(session, tenant_id=seed.other_tenant_id, event_type="admin.changed")

    assert other.sequence_no == 1
    assert other.prev_hash == GENESIS_HASH


def test_altered_row_is_detected(session: Session, seed: Seed) -> None:
    for index in range(3):
        append_event(
            session,
            tenant_id=seed.tenant_id,
            event_type="case.transitioned",
            payload_ref=f"sar_version:{uuid.UUID(int=index + 1)}",
            occurred_at=KNOWN_TIME + timedelta(minutes=index),
        )
    session.commit()

    # The trigger refuses the change, so simulate someone who dropped it first.
    with pytest.raises(DBAPIError, match="audit_event is append-only"):
        session.execute(text("UPDATE audit_event SET payload_ref = NULL WHERE sequence_no = 2"))
    session.rollback()

    session.execute(text("DROP TRIGGER audit_event_no_update"))
    session.execute(
        text(
            "UPDATE audit_event SET payload_ref = :ref "
            "WHERE tenant_id = :tenant AND sequence_no = 2"
        ),
        {"ref": f"sar_version:{uuid.UUID(int=99)}", "tenant": seed.tenant_id.hex},
    )
    session.commit()

    result = verify_tenant_chain(session, seed.tenant_id)
    assert result.ok is False
    assert result.first_bad_sequence_no == 2
    assert result.reason == "hash does not match row"


def test_deleted_row_is_detected_as_a_gap(session: Session, seed: Seed) -> None:
    for index in range(3):
        append_event(
            session,
            tenant_id=seed.tenant_id,
            event_type="case.transitioned",
            occurred_at=KNOWN_TIME + timedelta(minutes=index),
        )
    session.commit()

    with pytest.raises(DBAPIError, match="audit_event is append-only"):
        session.execute(text("DELETE FROM audit_event WHERE sequence_no = 2"))
    session.rollback()

    session.execute(text("DROP TRIGGER audit_event_no_delete"))
    session.execute(text("DELETE FROM audit_event WHERE sequence_no = 2"))
    session.commit()

    result = verify_tenant_chain(session, seed.tenant_id)
    assert result.ok is False
    assert result.first_bad_sequence_no == 2
    assert result.reason == "sequence gap or duplicate"


def test_verify_reports_a_broken_link_when_hash_is_consistent_but_prev_is_not() -> None:
    first = _record(sequence_no=1)
    second = _record(sequence_no=2, prev_hash="2" * 64)

    result = verify_chain([first, second])

    assert result.ok is False
    assert result.first_bad_sequence_no == 2
    assert result.reason == "prev_hash does not link"


def test_verify_accepts_an_intact_chain_built_in_memory() -> None:
    first = _record(sequence_no=1)
    second = _record(sequence_no=2, prev_hash=first.hash)

    assert verify_chain([second, first]).ok is True


def test_verify_refuses_records_from_two_tenants() -> None:
    first = _record(sequence_no=1)
    other = _record(sequence_no=1, tenant_id=uuid.uuid4())

    result = verify_chain([first, other])

    assert result.ok is False
    assert result.reason == "records span more than one tenant"


def test_stored_rows_are_plain_audit_events(session: Session, seed: Seed) -> None:
    event = append_event(session, tenant_id=seed.tenant_id, event_type="sign_in")
    session.commit()

    stored = session.get(AuditEvent, event.id)
    assert stored is not None
    assert stored.hash == event.hash
    assert len(stored.hash) == 64
