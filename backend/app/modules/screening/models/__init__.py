"""ORM models of the screening module (FR-SCR-01 to FR-SCR-03).

Lists are versioned by source, date and SHA-256 digest; every hit records the version it was
matched against. ``account_id`` and ``case_id`` are plain IDs: this module does not import
the cases or ingestion tables. Synthetic list data only in this repository.
"""

import uuid
from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    Float,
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


class ListStatus(StrEnum):
    SANCTIONED = "SANCTIONED"
    PEP = "PEP"


class MatchType(StrEnum):
    EXACT = "exact"
    NEAR = "near"


class HitDisposition(StrEnum):
    """Where a hit stands. ``true_match`` is only reached through a second approver."""

    OPEN = "open"
    FALSE_POSITIVE = "false_positive"
    NEEDS_REVIEW = "needs_review"
    TRUE_MATCH_PENDING = "true_match_pending"
    TRUE_MATCH = "true_match"


LIST_STATUS_VALUES = tuple(v.value for v in ListStatus)
MATCH_TYPE_VALUES = tuple(v.value for v in MatchType)
DISPOSITION_VALUES = tuple(v.value for v in HitDisposition)
ENTITY_TYPE_VALUES = ("ENTITY", "INDIVIDUAL")
# What an analyst can choose. Approval of a true match is a separate step.
ANALYST_CHOICES = ("false_positive", "true_match", "needs_review")


class ScreeningListVersion(Base):
    __tablename__ = "screening_list_version"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenant.id"), nullable=False)
    source: Mapped[str] = mapped_column(String(64), nullable=False)
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    list_date: Mapped[date] = mapped_column(Date, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    entry_count: Mapped[int] = mapped_column(Integer, nullable=False)
    loaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_screening_list_version_tenant_id_id"),
        UniqueConstraint("tenant_id", "source", "sha256", name="uq_screening_list_version_digest"),
        UniqueConstraint("tenant_id", "source", "version_no", name="uq_screening_list_version_no"),
        CheckConstraint("length(sha256) = 64", name="ck_screening_list_version_sha256"),
        CheckConstraint("version_no >= 1", name="ck_screening_list_version_no_positive"),
        CheckConstraint("entry_count >= 0", name="ck_screening_list_version_count"),
    )


class ScreeningListEntry(Base):
    __tablename__ = "screening_list_entry"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenant.id"), nullable=False)
    list_version_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    ordinal: Mapped[int] = mapped_column(
        Integer, nullable=False
    )  # file order; ties go to the first
    entity_name: Mapped[str] = mapped_column(String(255), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(16), nullable=False)
    program: Mapped[str] = mapped_column(String(64), nullable=False)
    country: Mapped[str] = mapped_column(String(8), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)

    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_screening_list_entry_tenant_id_id"),
        CheckConstraint(
            in_check("status", LIST_STATUS_VALUES), name="ck_screening_list_entry_status"
        ),
        CheckConstraint(
            in_check("entity_type", ENTITY_TYPE_VALUES), name="ck_screening_list_entry_type"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "list_version_id"],
            ["screening_list_version.tenant_id", "screening_list_version.id"],
            name="fk_screening_list_entry_version",
        ),
        Index("ix_screening_list_entry_version", "tenant_id", "list_version_id"),
    )


class ScreeningHit(Base):
    __tablename__ = "screening_hit"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenant.id"), nullable=False)
    list_version_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    entry_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    account_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    case_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    # The ledger txn_id the counterparty came from (the cite for the anomaly).
    subject_ref: Mapped[str] = mapped_column(String(64), nullable=False)
    counterparty_masked: Mapped[str] = mapped_column(String(255), nullable=False)
    score: Mapped[float] = mapped_column(Float, nullable=False)
    match_type: Mapped[str] = mapped_column(String(8), nullable=False)
    disposition: Mapped[str] = mapped_column(
        String(24), nullable=False, default=HitDisposition.OPEN.value
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_screening_hit_tenant_id_id"),
        UniqueConstraint(
            "tenant_id",
            "list_version_id",
            "entry_id",
            "subject_ref",
            name="uq_screening_hit_subject",
        ),
        CheckConstraint(in_check("match_type", MATCH_TYPE_VALUES), name="ck_screening_hit_match"),
        CheckConstraint(in_check("disposition", DISPOSITION_VALUES), name="ck_screening_hit_dispo"),
        CheckConstraint("score >= 0 AND score <= 1", name="ck_screening_hit_score"),
        ForeignKeyConstraint(
            ["tenant_id", "list_version_id"],
            ["screening_list_version.tenant_id", "screening_list_version.id"],
            name="fk_screening_hit_version",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "entry_id"],
            ["screening_list_entry.tenant_id", "screening_list_entry.id"],
            name="fk_screening_hit_entry",
        ),
        Index("ix_screening_hit_account", "tenant_id", "account_id"),
        Index("ix_screening_hit_case", "tenant_id", "case_id"),
    )


class ScreeningDisposition(Base):
    """One analyst decision on a hit, with a reason. A true match carries its approver."""

    __tablename__ = "screening_disposition"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenant.id"), nullable=False)
    hit_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    disposition: Mapped[str] = mapped_column(String(24), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    decided_by: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    approver_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            in_check("disposition", ANALYST_CHOICES), name="ck_screening_disposition_value"
        ),
        CheckConstraint("length(reason) > 0", name="ck_screening_disposition_reason"),
        CheckConstraint(
            "approver_id IS NULL OR approver_id <> decided_by",
            name="ck_screening_disposition_four_eyes",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "hit_id"],
            ["screening_hit.tenant_id", "screening_hit.id"],
            name="fk_screening_disposition_hit",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "decided_by"],
            ["app_user.tenant_id", "app_user.id"],
            name="fk_screening_disposition_user",
        ),
        Index("ix_screening_disposition_hit", "tenant_id", "hit_id", "decided_at"),
    )


__all__ = [
    "ANALYST_CHOICES",
    "DISPOSITION_VALUES",
    "LIST_STATUS_VALUES",
    "HitDisposition",
    "ListStatus",
    "MatchType",
    "ScreeningDisposition",
    "ScreeningHit",
    "ScreeningListEntry",
    "ScreeningListVersion",
]
