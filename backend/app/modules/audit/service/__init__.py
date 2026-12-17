"""Audit service: appends to a tenant's hash chain and verifies it (FR-AUD-01, FR-AUD-02).

Append runs in the caller's transaction. The unique (tenant_id, sequence_no) constraint
makes two concurrent appends fail instead of forking the chain; the failed action then
fails too (FR-AUD-04, fail closed).
"""

import uuid
from datetime import datetime

from sqlalchemy.orm import Session

from app.modules.audit.models import AuditEvent
from app.modules.audit.repository import AuditEventRepository
from app.modules.audit.service.chain import (
    GENESIS_HASH,
    ChainRecord,
    ChainVerification,
    build_record,
    utc_now,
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
