"""ORM model of the audit module (TECH_SPEC section 4; FR-AUD-01, FR-AUD-02).

The table is append-only. The migration adds database triggers that refuse UPDATE,
DELETE and TRUNCATE, and can revoke those privileges from the application role.

No foreign keys point from this table to actors or cases: erasure of linked rows must
never require changing the chain (TECH_SPEC section 4, ``AUDIT_EVENT``).
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class AuditEvent(Base):
    __tablename__ = "audit_event"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenant.id"), nullable=False)
    sequence_no: Mapped[int] = mapped_column(BigInteger, nullable=False)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    case_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    # ``<kind>:<uuid>`` reference to a record. IDs only, never narrative or identity values.
    payload_ref: Mapped[str | None] = mapped_column(String(80), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    prev_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    hash: Mapped[str] = mapped_column(String(64), nullable=False)

    __table_args__ = (
        UniqueConstraint("tenant_id", "sequence_no", name="uq_audit_event_tenant_sequence"),
        CheckConstraint("sequence_no >= 1", name="ck_audit_event_sequence_positive"),
        CheckConstraint(
            "length(prev_hash) = 64 AND length(hash) = 64", name="ck_audit_event_hash_length"
        ),
        Index("ix_audit_event_tenant_case", "tenant_id", "case_id"),
    )
