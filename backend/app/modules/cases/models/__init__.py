"""ORM models of the cases module (TECH_SPEC section 4; FR-CASE-02, FR-CASE-03).

``alert.account_id`` and ``alert.rule_version_id`` refer to ingestion and detection
rows that do not exist in schema v1; they are plain IDs until those tables land.
"""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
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


__all__ = [
    "CASE_STATE_VALUES",
    "Alert",
    "Case",
    "CaseComment",
    "CaseState",
    "CaseTransition",
]
