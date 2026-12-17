"""ORM models of the sar module (TECH_SPEC section 4; FR-SAR-04, FR-SAR-05, FR-SAR-07, FR-CASE-07).

Versions are immutable: the migration adds triggers that refuse UPDATE, DELETE and TRUNCATE
on ``sar_version``. Filing is internal only; there is no column for transmission.
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, in_check

APPROVAL_DECISIONS: tuple[str, ...] = ("approved", "rejected")


class SarDraft(Base):
    __tablename__ = "sar_draft"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenant.id"), nullable=False)
    case_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    author_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    # Set to true on insert and never false: the check constraint refuses any other value,
    # including on UPDATE (FR-SAR-05).
    requires_compliance_hitl: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_sar_draft_tenant_id_id"),
        CheckConstraint("requires_compliance_hitl = true", name="ck_sar_draft_hitl_required"),
        ForeignKeyConstraint(
            ["tenant_id", "case_id"], ["case.tenant_id", "case.id"], name="fk_sar_draft_case"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "author_id"],
            ["app_user.tenant_id", "app_user.id"],
            name="fk_sar_draft_author",
        ),
    )


class SarVersion(Base):
    """One immutable version of a draft. ``content_hash`` is the SHA-256 of ``content``."""

    __tablename__ = "sar_version"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenant.id"), nullable=False)
    sar_draft_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    author_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("sar_draft_id", "version_no", name="uq_sar_version_draft_number"),
        # Targets for the composite foreign keys of approval and filing_record.
        UniqueConstraint("sar_draft_id", "id", name="uq_sar_version_draft_id"),
        UniqueConstraint("sar_draft_id", "id", "author_id", name="uq_sar_version_draft_id_author"),
        CheckConstraint("version_no >= 1", name="ck_sar_version_number_positive"),
        CheckConstraint("length(content_hash) = 64", name="ck_sar_version_hash_length"),
        ForeignKeyConstraint(
            ["tenant_id", "sar_draft_id"],
            ["sar_draft.tenant_id", "sar_draft.id"],
            name="fk_sar_version_draft",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "author_id"],
            ["app_user.tenant_id", "app_user.id"],
            name="fk_sar_version_author",
        ),
    )


class Approval(Base):
    """A decision on one version. The approver must differ from its author (FR-CASE-07)."""

    __tablename__ = "approval"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenant.id"), nullable=False)
    sar_draft_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    sar_version_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    author_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    approver_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "id", "sar_draft_id", "sar_version_id", name="uq_approval_id_draft_version"
        ),
        CheckConstraint("approver_id <> author_id", name="ck_approval_not_self"),
        CheckConstraint(in_check("decision", APPROVAL_DECISIONS), name="ck_approval_decision"),
        ForeignKeyConstraint(
            ["tenant_id", "sar_draft_id"],
            ["sar_draft.tenant_id", "sar_draft.id"],
            name="fk_approval_draft",
        ),
        # The author in this row must be the author of the version it approves.
        ForeignKeyConstraint(
            ["sar_draft_id", "sar_version_id", "author_id"],
            ["sar_version.sar_draft_id", "sar_version.id", "sar_version.author_id"],
            name="fk_approval_version",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "approver_id"],
            ["app_user.tenant_id", "app_user.id"],
            name="fk_approval_approver",
        ),
    )


class FilingRecord(Base):
    """Internal filing decision only. The system never transmits a SAR (FR-SAR-07)."""

    __tablename__ = "filing_record"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenant.id"), nullable=False)
    sar_draft_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    sar_version_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    approval_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    recorded_by_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    version_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        UniqueConstraint("sar_draft_id", name="uq_filing_record_draft"),
        CheckConstraint("length(version_hash) = 64", name="ck_filing_record_hash_length"),
        ForeignKeyConstraint(
            ["sar_draft_id", "sar_version_id"],
            ["sar_version.sar_draft_id", "sar_version.id"],
            name="fk_filing_record_version",
        ),
        ForeignKeyConstraint(
            ["approval_id", "sar_draft_id", "sar_version_id"],
            ["approval.id", "approval.sar_draft_id", "approval.sar_version_id"],
            name="fk_filing_record_approval",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "recorded_by_id"],
            ["app_user.tenant_id", "app_user.id"],
            name="fk_filing_record_recorded_by",
        ),
    )
