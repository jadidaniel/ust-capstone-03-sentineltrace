"""ORM models of the kyc module (TECH_SPEC section 4; FR-KYC-01 to FR-KYC-08).

ADR-006: no column holds an identity-document number. The application row keeps the document
type, issuing country and expiry; the attestation row keeps the vendor result, vendor reference
and date. The customer's mobile number is stored masked only. The photo is never stored.
"""

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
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

APPLICATION_STATUSES: tuple[str, ...] = (
    "screened",
    "clear_pending_approval",
    "cleared",
    "escalated",
    "erased",
)
ATTESTATION_STATUSES: tuple[str, ...] = ("verified", "failed", "not_checked")
RISK_RATINGS: tuple[str, ...] = ("low", "medium", "high")
DECISIONS: tuple[str, ...] = ("clear", "escalate")
DECISION_STATUSES: tuple[str, ...] = ("final", "pending_second_approval", "superseded")


class KycApplication(Base):
    __tablename__ = "kyc_application"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenant.id"), nullable=False)
    created_by_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    full_name: Mapped[str] = mapped_column(String(100), nullable=False)
    aliases: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    address: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    country: Mapped[str] = mapped_column(String(2), nullable=False, default="")
    mobile_masked: Mapped[str] = mapped_column(String(24), nullable=False, default="")
    document_type: Mapped[str] = mapped_column(String(30), nullable=False)
    issuing_country: Mapped[str] = mapped_column(String(2), nullable=False, default="")
    document_expiry: Mapped[date | None] = mapped_column(Date, nullable=True)
    kyc_status: Mapped[str] = mapped_column(String(30), nullable=False)
    product: Mapped[str] = mapped_column(String(30), nullable=False)
    channel: Mapped[str] = mapped_column(String(30), nullable=False)
    pep_declared: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="screened")
    alert: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    alternate_identity: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    screening_result: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    watchlist_version: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    risk_rating: Mapped[str | None] = mapped_column(String(10), nullable=True)
    legal_hold: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    retention_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    next_review_due: Mapped[date | None] = mapped_column(Date, nullable=True)
    erased_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_kyc_application_tenant_id_id"),
        CheckConstraint(in_check("status", APPLICATION_STATUSES), name="ck_kyc_application_status"),
        CheckConstraint(
            "risk_rating IS NULL OR " + in_check("risk_rating", RISK_RATINGS),
            name="ck_kyc_application_risk_rating",
        ),
        Index("ix_kyc_application_tenant_due", "tenant_id", "next_review_due"),
    )


class KycAttestation(Base):
    """The vendor's document check result. Attestation fields only (ADR-006)."""

    __tablename__ = "kyc_attestation"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenant.id"), nullable=False)
    application_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    vendor_ref: Mapped[str] = mapped_column(String(64), nullable=False)
    attested_on: Mapped[date] = mapped_column(Date, nullable=False)
    recorded_by_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(in_check("status", ATTESTATION_STATUSES), name="ck_kyc_attestation_status"),
        ForeignKeyConstraint(
            ["tenant_id", "application_id"],
            ["kyc_application.tenant_id", "kyc_application.id"],
            name="fk_kyc_attestation_application",
        ),
        Index("ix_kyc_attestation_application", "tenant_id", "application_id"),
    )


class KycRiskRating(Base):
    """One computed rating with its factor breakdown. The latest row is the current rating."""

    __tablename__ = "kyc_risk_rating"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenant.id"), nullable=False)
    application_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    rating: Mapped[str] = mapped_column(String(10), nullable=False)
    score: Mapped[int] = mapped_column(Integer, nullable=False)
    factors: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
    policy_version: Mapped[str] = mapped_column(String(40), nullable=False)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        CheckConstraint(in_check("rating", RISK_RATINGS), name="ck_kyc_risk_rating_rating"),
        ForeignKeyConstraint(
            ["tenant_id", "application_id"],
            ["kyc_application.tenant_id", "kyc_application.id"],
            name="fk_kyc_risk_rating_application",
        ),
        Index("ix_kyc_risk_rating_application", "tenant_id", "application_id"),
    )


class KycDecision(Base):
    """An officer's clear or escalate. A high-risk clear waits for a different second approver."""

    __tablename__ = "kyc_decision"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenant.id"), nullable=False)
    application_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    decision: Mapped[str] = mapped_column(String(10), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    decided_by_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    approver_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(in_check("decision", DECISIONS), name="ck_kyc_decision_decision"),
        CheckConstraint(in_check("status", DECISION_STATUSES), name="ck_kyc_decision_status"),
        CheckConstraint(
            "approver_id IS NULL OR approver_id <> decided_by_id",
            name="ck_kyc_decision_four_eyes",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "application_id"],
            ["kyc_application.tenant_id", "kyc_application.id"],
            name="fk_kyc_decision_application",
        ),
        Index("ix_kyc_decision_application", "tenant_id", "application_id"),
    )
