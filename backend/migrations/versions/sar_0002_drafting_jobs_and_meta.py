"""SAR drafting jobs and draft provenance (MVP-1: FR-SAR-03, FR-SAR-09, FR-AI-03).

Revision ID: sar_0002
Revises: 0002_kyc
Create Date: 2026-12-17
Reversible: yes

Expand step only: two new tables, no change to existing tables or data.

- ``sar_draft_meta``: prompt version, model ID, provider, retention date, legal hold, erase mark.
- ``sar_job``: queued, running, succeeded or failed state with progress, lease and failure code.

``requires_compliance_hitl = true`` stays enforced by the check constraint that revision 0001
put on ``sar_draft``; nothing here relaxes it.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "sar_0002"
down_revision: str | None = "0002_kyc"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JOB_STATUSES = ("queued", "running", "succeeded", "failed")


def _uuid() -> sa.Uuid:
    return sa.Uuid(as_uuid=True)


def _now() -> sa.TextClause:
    return sa.text("CURRENT_TIMESTAMP")


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN (" + ", ".join(f"'{value}'" for value in values) + ")"


def upgrade() -> None:
    op.create_table(
        "sar_draft_meta",
        sa.Column("draft_id", _uuid(), nullable=False),
        sa.Column("tenant_id", _uuid(), nullable=False),
        sa.Column("prompt_id", sa.String(64), nullable=False),
        sa.Column("prompt_version", sa.String(32), nullable=False),
        sa.Column("model_id", sa.String(128), nullable=False),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("provider_label", sa.String(32), nullable=False),
        sa.Column("legal_hold", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("retain_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("erased_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.PrimaryKeyConstraint("draft_id", name="pk_sar_draft_meta"),
        sa.CheckConstraint("length(prompt_version) >= 1", name="ck_sar_draft_meta_prompt_version"),
        sa.CheckConstraint("length(model_id) >= 1", name="ck_sar_draft_meta_model_id"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"], name="fk_sar_draft_meta_tenant"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "draft_id"],
            ["sar_draft.tenant_id", "sar_draft.id"],
            name="fk_sar_draft_meta_draft",
        ),
    )
    op.create_table(
        "sar_job",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("tenant_id", _uuid(), nullable=False),
        sa.Column("case_id", _uuid(), nullable=False),
        sa.Column("requested_by_id", _uuid(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("progress", sa.Integer(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("draft_id", _uuid(), nullable=True),
        sa.Column("failure_code", sa.String(48), nullable=True),
        sa.Column("failure_detail", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.String(128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.PrimaryKeyConstraint("id", name="pk_sar_job"),
        sa.UniqueConstraint("tenant_id", "idempotency_key", name="uq_sar_job_tenant_idempotency"),
        sa.CheckConstraint(_in("status", JOB_STATUSES), name="ck_sar_job_status"),
        sa.CheckConstraint("progress >= 0 AND progress <= 100", name="ck_sar_job_progress"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"], name="fk_sar_job_tenant"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "case_id"], ["case.tenant_id", "case.id"], name="fk_sar_job_case"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "requested_by_id"],
            ["app_user.tenant_id", "app_user.id"],
            name="fk_sar_job_requested_by",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "draft_id"],
            ["sar_draft.tenant_id", "sar_draft.id"],
            name="fk_sar_job_draft",
        ),
    )
    op.create_index("ix_sar_job_tenant_id_case_id", "sar_job", ["tenant_id", "case_id"])


def downgrade() -> None:
    op.drop_table("sar_job")
    op.drop_table("sar_draft_meta")
