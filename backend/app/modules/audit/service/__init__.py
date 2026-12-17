"""Audit service: appends to a tenant's hash chain and verifies it (FR-AUD-01, FR-AUD-02).

``AuditWriter`` is the one entry point for other modules. It is bound to the caller's session,
so the audit row is written in the same transaction as the action it records. The unique
(tenant_id, sequence_no) constraint makes two concurrent appends fail instead of forking the
chain. A failed append raises, and the caller must not commit the action (fail closed).
"""

import uuid
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy.orm import Session

from app.modules.audit.models import AuditEvent
from app.modules.audit.repository import AuditEventRepository
from app.modules.audit.schemas import AuditEventType
from app.modules.audit.service.chain import (
    GENESIS_HASH,
    AuditRuleError,
    ChainRecord,
    ChainVerification,
    build_record,
    utc_now,
    validate_payload_ref,
    verify_chain,
)


def append_event(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    event_type: str,
    actor_id: uuid.UUID | None = None,
    case_id: uuid.UUID | None = None,
    payload_ref: str | None = None,
    occurred_at: datetime | None = None,
) -> AuditEvent:
    """Low-level append. Use ``AuditWriter.record`` from other modules."""
    repo = AuditEventRepository(session)
    latest = repo.latest(tenant_id)
    sequence_no = 1 if latest is None else latest.sequence_no + 1
    prev_hash = GENESIS_HASH if latest is None else latest.hash

    record = build_record(
        tenant_id=tenant_id,
        sequence_no=sequence_no,
        prev_hash=prev_hash,
        event_type=event_type,
        occurred_at=utc_now() if occurred_at is None else occurred_at,
        actor_id=actor_id,
        case_id=case_id,
        payload_ref=payload_ref,
    )
    event = AuditEvent(
        id=uuid.uuid4(),
        tenant_id=record.tenant_id,
        sequence_no=record.sequence_no,
        actor_id=record.actor_id,
        case_id=record.case_id,
        event_type=record.event_type,
        payload_ref=record.payload_ref,
        occurred_at=record.occurred_at,
        prev_hash=record.prev_hash,
        hash=record.hash,
    )
    repo.add(event)
    return event


class AuditWriter:
    """Records audit events in the session it was created with (FR-AUD-01, FR-AUD-04).

    Create one per unit of work and pass the same session to the action that calls it.
    """

    def __init__(self, session: Session) -> None:
        self._session = session

    def record(
        self,
        *,
        tenant_id: uuid.UUID,
        actor_id: uuid.UUID | None,
        case_id: uuid.UUID | None,
        event_type: AuditEventType,
        payload_refs: Sequence[str] = (),
    ) -> None:
        """Append one event. ``payload_refs`` holds IDs only, as ``<kind>:<uuid>``.

        Schema v1 stores one reference per event, so more than one is refused. Refusal
        messages name the rule and never echo the rejected value.
        """
        if len(payload_refs) > 1:
            raise AuditRuleError("an audit event carries at most one payload_ref in schema v1")
        payload_ref: str | None = None
        if payload_refs:
            candidate = payload_refs[0]
            if not isinstance(candidate, str):
                raise AuditRuleError("payload_ref must be a string")
            validate_payload_ref(candidate)
            payload_ref = candidate
        try:
            event_value = AuditEventType(event_type).value
        except ValueError:
            raise AuditRuleError("event_type is not in the closed AuditEventType list") from None

        append_event(
            self._session,
            tenant_id=tenant_id,
            event_type=event_value,
            actor_id=actor_id,
            case_id=case_id,
            payload_ref=payload_ref,
        )

    def verify_chain(self, tenant_id: uuid.UUID) -> ChainVerification:
        """Check the tenant chain. ``first_bad_sequence_no`` is set when it is broken."""
        return verify_tenant_chain(self._session, tenant_id)


def verify_tenant_chain(session: Session, tenant_id: uuid.UUID) -> ChainVerification:
    rows = AuditEventRepository(session).list_chain(tenant_id)
    records = [
        ChainRecord(
            tenant_id=row.tenant_id,
            sequence_no=row.sequence_no,
            actor_id=row.actor_id,
            case_id=row.case_id,
            event_type=row.event_type,
            payload_ref=row.payload_ref,
            occurred_at=row.occurred_at,
            prev_hash=row.prev_hash,
            hash=row.hash,
        )
        for row in rows
    ]
    return verify_chain(records)
