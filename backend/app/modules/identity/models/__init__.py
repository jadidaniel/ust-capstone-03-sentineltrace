"""ORM models of the identity module (TECH_SPEC section 4; FR-SEC-02, FR-SEC-03, FR-CASE-03).

Roles come from the IdP group mapping and are stored as values only; no request
decides a role. No column here holds an identity-document number (ADR-006).
"""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    String,
    UniqueConstraint,
    Uuid,
    func,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, in_check


class Role(StrEnum):
    """Roles from PRD_v2 section 3 (FR-SEC-02)."""

    ANALYST = "analyst"
    SENIOR_INVESTIGATOR = "senior_investigator"
    COMPLIANCE_OFFICER = "compliance_officer"
    ADMIN = "admin"
    AUDITOR = "auditor"
    PLATFORM_OPERATOR = "platform_operator"
    MODEL_RISK_VALIDATOR = "model_risk_validator"


ROLE_VALUES: tuple[str, ...] = tuple(role.value for role in Role)


class Tenant(Base):
    __tablename__ = "tenant"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    slug: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (UniqueConstraint("slug", name="uq_tenant_slug"),)


class AppUser(Base):
    """A person known to the platform. Only the IdP subject is kept, no name or contact."""

    __tablename__ = "app_user"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenant.id"), nullable=False)
    external_subject: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_app_user_tenant_id_id"),
        UniqueConstraint("tenant_id", "external_subject", name="uq_app_user_tenant_subject"),
    )


class Team(Base):
    __tablename__ = "team"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenant.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)

    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_team_tenant_id_id"),
        UniqueConstraint("tenant_id", "name", name="uq_team_tenant_name"),
    )


class TeamMember(Base):
    __tablename__ = "team_member"

    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenant.id"), nullable=False)
    team_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "team_id"], ["team.tenant_id", "team.id"], name="fk_team_member_team"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "user_id"],
            ["app_user.tenant_id", "app_user.id"],
            name="fk_team_member_user",
        ),
    )


class RoleAssignment(Base):
    """A role granted to a user by the IdP group mapping. ``idp_group`` records the source."""

    __tablename__ = "role_assignment"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenant.id"), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    role: Mapped[str] = mapped_column(String(40), nullable=False)
    idp_group: Mapped[str] = mapped_column(String(255), nullable=False)
    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(in_check("role", ROLE_VALUES), name="ck_role_assignment_role"),
        UniqueConstraint("tenant_id", "user_id", "role", name="uq_role_assignment_user_role"),
        ForeignKeyConstraint(
            ["tenant_id", "user_id"],
            ["app_user.tenant_id", "app_user.id"],
            name="fk_role_assignment_user",
        ),
    )


class AccountAssignment(Base):
    """Grants one user or one team access to one account (FR-CASE-03, ReBAC).

    Exactly one of ``user_id`` and ``team_id`` is set. ``account_id`` refers to the
    ingestion module's account; it has no foreign key until that table exists.
    """

    __tablename__ = "account_assignment"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenant.id"), nullable=False)
    account_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    team_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "(user_id IS NULL) <> (team_id IS NULL)", name="ck_account_assignment_one_grantee"
        ),
        UniqueConstraint("tenant_id", "account_id", "user_id", name="uq_account_assignment_user"),
        UniqueConstraint("tenant_id", "account_id", "team_id", name="uq_account_assignment_team"),
        ForeignKeyConstraint(
            ["tenant_id", "user_id"],
            ["app_user.tenant_id", "app_user.id"],
            name="fk_account_assignment_user",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "team_id"],
            ["team.tenant_id", "team.id"],
            name="fk_account_assignment_team",
        ),
    )
