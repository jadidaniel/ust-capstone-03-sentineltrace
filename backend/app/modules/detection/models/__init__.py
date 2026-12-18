"""ORM models of the detection module (TECH_SPEC section 4; FR-DET-02, FR-DET-03, FR-DET-05).

Rule versions are rows that are never edited in place: a change is a new row. The four-eyes
rule is a check constraint as well as a service rule, so no code path can record an activation
approved by the version's own author.

The ``alert`` table belongs to the cases module's ORM (a case points at it). Detection writes
that row through ``ALERT_TABLE``, a bare table construct that is not part of the metadata, and
keeps everything else about the alert in ``alert_detail``.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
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
    column,
    func,
    table,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, in_check
from app.modules.detection.schemas.rules import RULE_KEYS, RULE_STATUSES, STATUS_ACTIVE

SEVERITIES: tuple[str, ...] = ("low", "medium", "high")
ALERT_STATUSES: tuple[str, ...] = ("open",)
_ACTIVE_ONLY = text(f"status = '{STATUS_ACTIVE}'")

# The cases module's alert row, written by detection (columns as in revision 0001).
ALERT_TABLE = table(
    "alert",
    column("id", Uuid(as_uuid=True)),
    column("tenant_id", Uuid(as_uuid=True)),
    column("account_id", Uuid(as_uuid=True)),
    column("rule_version_id", Uuid(as_uuid=True)),
    column("observed_at", DateTime(timezone=True)),
)


class RuleVersion(Base):
    __tablename__ = "rule_version"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenant.id"), nullable=False)
    rule_key: Mapped[str] = mapped_column(String(32), nullable=False)
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    params: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    # The built-in baseline has no author and no approver; every other version has both
    # before it can be active.
    is_baseline: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    author_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_rule_version_tenant_id_id"),
        UniqueConstraint(
            "tenant_id", "rule_key", "version_no", name="uq_rule_version_tenant_key_number"
        ),
        CheckConstraint(in_check("rule_key", RULE_KEYS), name="ck_rule_version_rule_key"),
        CheckConstraint(in_check("status", RULE_STATUSES), name="ck_rule_version_status"),
        CheckConstraint("version_no >= 1", name="ck_rule_version_number_positive"),
        # Four-eyes (FR-DET-03): the approver is never the author.
        CheckConstraint(
            "approved_by IS NULL OR author_id IS NULL OR approved_by <> author_id",
            name="ck_rule_version_four_eyes",
        ),
        CheckConstraint(
            "status = 'draft' OR is_baseline = true OR approved_by IS NOT NULL",
            name="ck_rule_version_approved",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "author_id"],
            ["app_user.tenant_id", "app_user.id"],
            name="fk_rule_version_author",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "approved_by"],
            ["app_user.tenant_id", "app_user.id"],
            name="fk_rule_version_approver",
        ),
        # At most one active version per rule and tenant.
        Index(
            "uq_rule_version_one_active",
            "tenant_id",
            "rule_key",
            unique=True,
            sqlite_where=_ACTIVE_ONLY,
            postgresql_where=_ACTIVE_ONLY,
        ),
    )


class AlertDetail(Base):
    """Detection's view of an alert: typology, window and the union of the cited transactions."""

    __tablename__ = "alert_detail"

    alert_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenant.id"), nullable=False)
    account_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    account_ref: Mapped[str] = mapped_column(String(64), nullable=False)
    typology: Mapped[str] = mapped_column(String(32), nullable=False)
    severity: Mapped[str] = mapped_column(String(8), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    window_start: Mapped[str] = mapped_column(String(32), nullable=False)
    window_end: Mapped[str] = mapped_column(String(32), nullable=False)
    txn_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    timestamps: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    finding_count: Mapped[int] = mapped_column(Integer, nullable=False)
    rule_version: Mapped[str] = mapped_column(String(64), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(in_check("severity", SEVERITIES), name="ck_alert_detail_severity"),
        CheckConstraint(in_check("status", ALERT_STATUSES), name="ck_alert_detail_status"),
        CheckConstraint("finding_count >= 1", name="ck_alert_detail_finding_count"),
        ForeignKeyConstraint(
            ["tenant_id", "alert_id"], ["alert.tenant_id", "alert.id"], name="fk_alert_detail_alert"
        ),
        Index(
            "ix_alert_detail_tenant_id_account_id_typology", "tenant_id", "account_id", "typology"
        ),
        Index("ix_alert_detail_tenant_id_severity", "tenant_id", "severity"),
    )


class Finding(Base):
    """One typology result, with the rule version that produced it (FR-DET-02)."""

    __tablename__ = "finding"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenant.id"), nullable=False)
    alert_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    rule_version_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    rule_version: Mapped[str] = mapped_column(String(64), nullable=False)
    batch_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    account_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    typology: Mapped[str] = mapped_column(String(32), nullable=False)
    severity: Mapped[str] = mapped_column(String(8), nullable=False)
    txn_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    timestamps: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    first_ts: Mapped[str] = mapped_column(String(32), nullable=False)
    last_ts: Mapped[str] = mapped_column(String(32), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    # SHA-256 over rule version, account, typology and the sorted txn_ids: a re-run of the same
    # batch under the same version finds the finding already stored and adds nothing.
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("tenant_id", "fingerprint", name="uq_finding_tenant_fingerprint"),
        CheckConstraint(in_check("severity", SEVERITIES), name="ck_finding_severity"),
        CheckConstraint("length(fingerprint) = 64", name="ck_finding_fingerprint_length"),
        ForeignKeyConstraint(
            ["tenant_id", "alert_id"], ["alert.tenant_id", "alert.id"], name="fk_finding_alert"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "rule_version_id"],
            ["rule_version.tenant_id", "rule_version.id"],
            name="fk_finding_rule_version",
        ),
        Index("ix_finding_tenant_id_alert_id", "tenant_id", "alert_id"),
    )
