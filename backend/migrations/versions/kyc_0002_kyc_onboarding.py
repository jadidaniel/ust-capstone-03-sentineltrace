"""KYC onboarding tables (MVP-2): application, attestation, risk rating, decision.

Revision ID: 0002_kyc
Revises: 0001
Create Date: 2026-12-17
Reversible: yes

Expand step only: four new tables, no change to existing data (DEPLOYMENT section 4).
ADR-006: no column holds an identity-document number; attestations carry the vendor result,
vendor reference and date only. Constraint names match the ORM models in modules/kyc/models.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_kyc"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APPLICATION_STATUSES = ("screened", "clear_pending_approval", "cleared", "escalated", "erased")
ATTESTATION_STATUSES = ("verified", "failed", "not_checked")
RISK_RATINGS = ("low", "medium", "high")
DECISIONS = ("clear", "escalate")
DECISION_STATUSES = ("final", "pending_second_approval", "superseded")


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN (" + ", ".join(f"'{value}'" for value in values) + ")"


def _uuid() -> sa.Uuid:
    return sa.Uuid(as_uuid=True)


def _now() -> sa.TextClause:
    return sa.text("CURRENT_TIMESTAMP")


def _tenant_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"], name=f"fk_{table}_tenant")


def _application_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["tenant_id", "application_id"],
        ["kyc_application.tenant_id", "kyc_application.id"],
        name=f"fk_{table}_application",
    )


def upgrade() -> None:
    op.create_table(
        "kyc_application",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("tenant_id", _uuid(), nullable=False),
        sa.Column("created_by_id", _uuid(), nullable=False),
        sa.Column("full_name", sa.String(100), nullable=False),
        sa.Column("aliases", sa.JSON(), nullable=False),
        sa.Column("address", sa.String(200), nullable=False),
        sa.Column("country", sa.String(2), nullable=False),
        sa.Column("mobile_masked", sa.String(24), nullable=False),
        sa.Column("document_type", sa.String(30), nullable=False),
        sa.Column("issuing_country", sa.String(2), nullable=False),
        sa.Column("document_expiry", sa.Date(), nullable=True),
        sa.Column("kyc_status", sa.String(30), nullable=False),
        sa.Column("product", sa.String(30), nullable=False),
        sa.Column("channel", sa.String(30), nullable=False),
        sa.Column("pep_declared", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("alert", sa.Boolean(), nullable=False),
        sa.Column("alternate_identity", sa.Boolean(), nullable=False),
        sa.Column("screening_result", sa.JSON(), nullable=False),
        sa.Column("watchlist_version", sa.String(64), nullable=False),
        sa.Column("risk_rating", sa.String(10), nullable=True),
        sa.Column("legal_hold", sa.Boolean(), nullable=False),
        sa.Column("retention_until", sa.Date(), nullable=True),
        sa.Column("next_review_due", sa.Date(), nullable=True),
        sa.Column("erased_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.PrimaryKeyConstraint("id", name="pk_kyc_application"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_kyc_application_tenant_id_id"),
        sa.CheckConstraint(_in("status", APPLICATION_STATUSES), name="ck_kyc_application_status"),
        sa.CheckConstraint(
            "risk_rating IS NULL OR " + _in("risk_rating", RISK_RATINGS),
            name="ck_kyc_application_risk_rating",
        ),
        _tenant_fk("kyc_application"),
    )
    op.create_index(
        "ix_kyc_application_tenant_due", "kyc_application", ["tenant_id", "next_review_due"]
    )

    op.create_table(
        "kyc_attestation",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("tenant_id", _uuid(), nullable=False),
        sa.Column("application_id", _uuid(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("vendor_ref", sa.String(64), nullable=False),
        sa.Column("attested_on", sa.Date(), nullable=False),
        sa.Column("recorded_by_id", _uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.PrimaryKeyConstraint("id", name="pk_kyc_attestation"),
        sa.CheckConstraint(_in("status", ATTESTATION_STATUSES), name="ck_kyc_attestation_status"),
        _application_fk("kyc_attestation"),
        _tenant_fk("kyc_attestation"),
    )
    op.create_index(
        "ix_kyc_attestation_application", "kyc_attestation", ["tenant_id", "application_id"]
    )

    op.create_table(
        "kyc_risk_rating",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("tenant_id", _uuid(), nullable=False),
        sa.Column("application_id", _uuid(), nullable=False),
        sa.Column("rating", sa.String(10), nullable=False),
        sa.Column("score", sa.Integer(), nullable=False),
        sa.Column("factors", sa.JSON(), nullable=False),
        sa.Column("policy_version", sa.String(40), nullable=False),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_kyc_risk_rating"),
        sa.CheckConstraint(_in("rating", RISK_RATINGS), name="ck_kyc_risk_rating_rating"),
        _application_fk("kyc_risk_rating"),
        _tenant_fk("kyc_risk_rating"),
    )
    op.create_index(
        "ix_kyc_risk_rating_application", "kyc_risk_rating", ["tenant_id", "application_id"]
    )

    op.create_table(
        "kyc_decision",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("tenant_id", _uuid(), nullable=False),
        sa.Column("application_id", _uuid(), nullable=False),
        sa.Column("decision", sa.String(10), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("decided_by_id", _uuid(), nullable=False),
        sa.Column("approver_id", _uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_kyc_decision"),
        sa.CheckConstraint(_in("decision", DECISIONS), name="ck_kyc_decision_decision"),
        sa.CheckConstraint(_in("status", DECISION_STATUSES), name="ck_kyc_decision_status"),
        sa.CheckConstraint(
            "approver_id IS NULL OR approver_id <> decided_by_id",
            name="ck_kyc_decision_four_eyes",
        ),
        _application_fk("kyc_decision"),
        _tenant_fk("kyc_decision"),
    )
    op.create_index("ix_kyc_decision_application", "kyc_decision", ["tenant_id", "application_id"])


def downgrade() -> None:
    op.drop_table("kyc_decision")
    op.drop_table("kyc_risk_rating")
    op.drop_table("kyc_attestation")
    op.drop_table("kyc_application")
