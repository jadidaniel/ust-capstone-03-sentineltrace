"""ORM models of the cases module (TECH_SPEC section 4; FR-CASE-02, FR-CASE-03).

``alert.account_id`` and ``alert.rule_version_id`` refer to ingestion and detection
rows that do not exist in schema v1; they are plain IDs until those tables land.
"""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, in_check


class CaseState(StrEnum):
    """Case states from FR-CASE-02. The stored value is the label itself."""

    NEW = "New"
    ASSIGNED = "Assigned"
    INVESTIGATING = "Investigating"
    DRAFTING = "Drafting"
    OFFICER_REVIEW = "Officer review"
    APPROVED = "Approved"
    FILED_INTERNAL = "Filed (internal)"
    REJECTED = "Rejected"
    CLOSED = "Closed"


CASE_STATE_VALUES: tuple[str, ...] = tuple(state.value for state in CaseState)


class Priority(StrEnum):
    """Case priority. It sets the SLA window (FR-CASE-04)."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


PRIORITY_VALUES: tuple[str, ...] = tuple(p.value for p in Priority)


class CloseReason(StrEnum):
    """Reason codes for closing a case (FR-CASE-08)."""

    NO_SAR = "no_sar"
    SAR_FILED_INTERNALLY = "sar_filed_internally"
    FALSE_POSITIVE = "false_positive"


CLOSE_REASON_VALUES: tuple[str, ...] = tuple(r.value for r in CloseReason)


class ScanStatus(StrEnum):
    """Malware scan result stored with an attachment. Infected files are never stored."""

    CLEAN = "clean"


SCAN_STATUS_VALUES: tuple[str, ...] = tuple(s.value for s in ScanStatus)


class Alert(Base):
    __tablename__ = "alert"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenant.id"), nullable=False)
    account_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    rule_version_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_alert_tenant_id_id"),
        Index("ix_alert_tenant_id_account_id", "tenant_id", "account_id"),
    )


class Case(Base):
    __tablename__ = "case"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenant.id"), nullable=False)
    alert_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    # Copied from the alert so that ReBAC list queries filter on the case row (FR-CASE-03).
    account_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False, default=CaseState.NEW.value)
    assignee_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_case_tenant_id_id"),
        UniqueConstraint("tenant_id", "alert_id", name="uq_case_tenant_alert"),
        ForeignKeyConstraint(
            ["tenant_id", "alert_id"], ["alert.tenant_id", "alert.id"], name="fk_case_alert"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "assignee_id"],
            ["app_user.tenant_id", "app_user.id"],
            name="fk_case_assignee",
        ),
        CheckConstraint(in_check("state", CASE_STATE_VALUES), name="ck_case_state"),
        CheckConstraint("version >= 1", name="ck_case_version_positive"),
        Index("ix_case_tenant_id_account_id", "tenant_id", "account_id"),
    )


class CaseTransition(Base):
    """History of state changes. Each row is written with the change it records."""

    __tablename__ = "case_transition"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenant.id"), nullable=False)
    case_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    from_state: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_state: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        CheckConstraint(in_check("to_state", CASE_STATE_VALUES), name="ck_case_transition_to"),
        CheckConstraint(
            f"from_state IS NULL OR {in_check('from_state', CASE_STATE_VALUES)}",
            name="ck_case_transition_from",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "case_id"], ["case.tenant_id", "case.id"], name="fk_case_transition_case"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "actor_id"],
            ["app_user.tenant_id", "app_user.id"],
            name="fk_case_transition_actor",
        ),
        Index("ix_case_transition_case_id", "tenant_id", "case_id", "occurred_at"),
    )


class CaseComment(Base):
    __tablename__ = "case_comment"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenant.id"), nullable=False)
    case_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    author_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint("length(body) > 0", name="ck_case_comment_body_not_empty"),
        ForeignKeyConstraint(
            ["tenant_id", "case_id"], ["case.tenant_id", "case.id"], name="fk_case_comment_case"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "author_id"],
            ["app_user.tenant_id", "app_user.id"],
            name="fk_case_comment_author",
        ),
    )


class CaseSla(Base):
    """SLA timer of one case (FR-CASE-04). ``breached_at`` is set once, at the first breach."""

    __tablename__ = "case_sla"

    case_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenant.id"), nullable=False)
    priority: Mapped[str] = mapped_column(String(16), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    breached_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(in_check("priority", PRIORITY_VALUES), name="ck_case_sla_priority"),
        CheckConstraint("due_at > started_at", name="ck_case_sla_window"),
        ForeignKeyConstraint(
            ["tenant_id", "case_id"], ["case.tenant_id", "case.id"], name="fk_case_sla_case"
        ),
        Index("ix_case_sla_tenant_id_due_at", "tenant_id", "due_at"),
    )


class CaseClosure(Base):
    """Why and by whom a case was closed. Closed cases are read-only (FR-CASE-08)."""

    __tablename__ = "case_closure"

    case_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenant.id"), nullable=False)
    reason_code: Mapped[str] = mapped_column(String(32), nullable=False)
    closed_by: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    closed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        CheckConstraint(
            in_check("reason_code", CLOSE_REASON_VALUES), name="ck_case_closure_reason"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "case_id"], ["case.tenant_id", "case.id"], name="fk_case_closure_case"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "closed_by"],
            ["app_user.tenant_id", "app_user.id"],
            name="fk_case_closure_user",
        ),
    )


class CaseAttachment(Base):
    """Metadata of a file kept in object storage. The bytes are never in the database."""

    __tablename__ = "case_attachment"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenant.id"), nullable=False)
    case_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    uploaded_by: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(100), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(255), nullable=False)
    scan_status: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint("size_bytes > 0", name="ck_case_attachment_size"),
        CheckConstraint("length(sha256) = 64", name="ck_case_attachment_sha256"),
        CheckConstraint(
            in_check("scan_status", SCAN_STATUS_VALUES), name="ck_case_attachment_scan"
        ),
        UniqueConstraint("tenant_id", "storage_key", name="uq_case_attachment_storage_key"),
        ForeignKeyConstraint(
            ["tenant_id", "case_id"], ["case.tenant_id", "case.id"], name="fk_case_attachment_case"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "uploaded_by"],
            ["app_user.tenant_id", "app_user.id"],
            name="fk_case_attachment_user",
        ),
        Index("ix_case_attachment_case_id", "tenant_id", "case_id"),
    )


__all__ = [
    "CASE_STATE_VALUES",
    "CLOSE_REASON_VALUES",
    "PRIORITY_VALUES",
    "SCAN_STATUS_VALUES",
    "Alert",
    "Case",
    "CaseAttachment",
    "CaseClosure",
    "CaseComment",
    "CaseSla",
    "CaseState",
    "CaseTransition",
    "CloseReason",
    "Priority",
    "ScanStatus",
]
