"""Case SLA, closure and attachments; sanctions and PEP screening (S1.3).

Revision ID: cases_scr_0004
Revises: rag_0003
Create Date: 2026-12-18
Reversible: yes

Expand step only: new tables, no change to existing tables or data.

- ``case_sla``, ``case_closure``, ``case_attachment``: FR-CASE-04, FR-CASE-08, FR-CASE-05.
- ``screening_list_version``, ``screening_list_entry``, ``screening_hit``,
  ``screening_disposition``: FR-SCR-01 to FR-SCR-03. A true match carries a second approver,
  enforced by a check constraint as well as in the service.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "cases_scr_0004"
down_revision: str | None = "det_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PRIORITIES = ("low", "medium", "high", "critical")
CLOSE_REASONS = ("no_sar", "sar_filed_internally", "false_positive")
SCAN_STATUSES = ("clean",)
LIST_STATUSES = ("SANCTIONED", "PEP")
ENTITY_TYPES = ("ENTITY", "INDIVIDUAL")
MATCH_TYPES = ("exact", "near")
HIT_DISPOSITIONS = ("open", "false_positive", "needs_review", "true_match_pending", "true_match")
ANALYST_CHOICES = ("false_positive", "true_match", "needs_review")


def _uuid() -> sa.Uuid:
    return sa.Uuid(as_uuid=True)


def _now() -> sa.TextClause:
    return sa.text("CURRENT_TIMESTAMP")


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN (" + ", ".join(f"'{value}'" for value in values) + ")"


def _tenant_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"], name=f"fk_{table}_tenant")


def _case_fk(name: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["tenant_id", "case_id"], ["case.tenant_id", "case.id"], name=name
    )


def _user_fk(column: str, name: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["tenant_id", column], ["app_user.tenant_id", "app_user.id"], name=name
    )


def _create_case_tables() -> None:
    op.create_table(
        "case_sla",
        sa.Column("case_id", _uuid(), nullable=False),
        sa.Column("tenant_id", _uuid(), nullable=False),
        sa.Column("priority", sa.String(16), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("breached_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("case_id", name="pk_case_sla"),
        sa.CheckConstraint(_in("priority", PRIORITIES), name="ck_case_sla_priority"),
        sa.CheckConstraint("due_at > started_at", name="ck_case_sla_window"),
        _case_fk("fk_case_sla_case"),
        _tenant_fk("case_sla"),
    )
    op.create_index("ix_case_sla_tenant_id_due_at", "case_sla", ["tenant_id", "due_at"])

    op.create_table(
        "case_closure",
        sa.Column("case_id", _uuid(), nullable=False),
        sa.Column("tenant_id", _uuid(), nullable=False),
        sa.Column("reason_code", sa.String(32), nullable=False),
        sa.Column("closed_by", _uuid(), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("case_id", name="pk_case_closure"),
        sa.CheckConstraint(_in("reason_code", CLOSE_REASONS), name="ck_case_closure_reason"),
        _case_fk("fk_case_closure_case"),
        _user_fk("closed_by", "fk_case_closure_user"),
        _tenant_fk("case_closure"),
    )

    op.create_table(
        "case_attachment",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("tenant_id", _uuid(), nullable=False),
        sa.Column("case_id", _uuid(), nullable=False),
        sa.Column("uploaded_by", _uuid(), nullable=False),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("content_type", sa.String(100), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("storage_key", sa.String(255), nullable=False),
        sa.Column("scan_status", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.PrimaryKeyConstraint("id", name="pk_case_attachment"),
        sa.CheckConstraint("size_bytes > 0", name="ck_case_attachment_size"),
        sa.CheckConstraint("length(sha256) = 64", name="ck_case_attachment_sha256"),
        sa.CheckConstraint(_in("scan_status", SCAN_STATUSES), name="ck_case_attachment_scan"),
        sa.UniqueConstraint("tenant_id", "storage_key", name="uq_case_attachment_storage_key"),
        _case_fk("fk_case_attachment_case"),
        _user_fk("uploaded_by", "fk_case_attachment_user"),
        _tenant_fk("case_attachment"),
    )
    op.create_index("ix_case_attachment_case_id", "case_attachment", ["tenant_id", "case_id"])


def _create_screening_tables() -> None:
    op.create_table(
        "screening_list_version",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("tenant_id", _uuid(), nullable=False),
        sa.Column("source", sa.String(64), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("list_date", sa.Date(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("entry_count", sa.Integer(), nullable=False),
        sa.Column("loaded_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.PrimaryKeyConstraint("id", name="pk_screening_list_version"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_screening_list_version_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id", "source", "sha256", name="uq_screening_list_version_digest"
        ),
        sa.UniqueConstraint(
            "tenant_id", "source", "version_no", name="uq_screening_list_version_no"
        ),
        sa.CheckConstraint("length(sha256) = 64", name="ck_screening_list_version_sha256"),
        sa.CheckConstraint("version_no >= 1", name="ck_screening_list_version_no_positive"),
        sa.CheckConstraint("entry_count >= 0", name="ck_screening_list_version_count"),
        _tenant_fk("screening_list_version"),
    )

    op.create_table(
        "screening_list_entry",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("tenant_id", _uuid(), nullable=False),
        sa.Column("list_version_id", _uuid(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("entity_name", sa.String(255), nullable=False),
        sa.Column("entity_type", sa.String(16), nullable=False),
        sa.Column("program", sa.String(64), nullable=False),
        sa.Column("country", sa.String(8), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_screening_list_entry"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_screening_list_entry_tenant_id_id"),
        sa.CheckConstraint(_in("status", LIST_STATUSES), name="ck_screening_list_entry_status"),
        sa.CheckConstraint(_in("entity_type", ENTITY_TYPES), name="ck_screening_list_entry_type"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "list_version_id"],
            ["screening_list_version.tenant_id", "screening_list_version.id"],
            name="fk_screening_list_entry_version",
        ),
        _tenant_fk("screening_list_entry"),
    )
    op.create_index(
        "ix_screening_list_entry_version", "screening_list_entry", ["tenant_id", "list_version_id"]
    )

    op.create_table(
        "screening_hit",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("tenant_id", _uuid(), nullable=False),
        sa.Column("list_version_id", _uuid(), nullable=False),
        sa.Column("entry_id", _uuid(), nullable=False),
        sa.Column("account_id", _uuid(), nullable=True),
        sa.Column("case_id", _uuid(), nullable=True),
        sa.Column("subject_ref", sa.String(64), nullable=False),
        sa.Column("counterparty_masked", sa.String(255), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("match_type", sa.String(8), nullable=False),
        sa.Column("disposition", sa.String(24), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.PrimaryKeyConstraint("id", name="pk_screening_hit"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_screening_hit_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id",
            "list_version_id",
            "entry_id",
            "subject_ref",
            name="uq_screening_hit_subject",
        ),
        sa.CheckConstraint(_in("match_type", MATCH_TYPES), name="ck_screening_hit_match"),
        sa.CheckConstraint(_in("disposition", HIT_DISPOSITIONS), name="ck_screening_hit_dispo"),
        sa.CheckConstraint("score >= 0 AND score <= 1", name="ck_screening_hit_score"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "list_version_id"],
            ["screening_list_version.tenant_id", "screening_list_version.id"],
            name="fk_screening_hit_version",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "entry_id"],
            ["screening_list_entry.tenant_id", "screening_list_entry.id"],
            name="fk_screening_hit_entry",
        ),
        _tenant_fk("screening_hit"),
    )
    op.create_index("ix_screening_hit_account", "screening_hit", ["tenant_id", "account_id"])
    op.create_index("ix_screening_hit_case", "screening_hit", ["tenant_id", "case_id"])

    op.create_table(
        "screening_disposition",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("tenant_id", _uuid(), nullable=False),
        sa.Column("hit_id", _uuid(), nullable=False),
        sa.Column("disposition", sa.String(24), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("decided_by", _uuid(), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("approver_id", _uuid(), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_screening_disposition"),
        sa.CheckConstraint(
            _in("disposition", ANALYST_CHOICES), name="ck_screening_disposition_value"
        ),
        sa.CheckConstraint("length(reason) > 0", name="ck_screening_disposition_reason"),
        sa.CheckConstraint(
            "approver_id IS NULL OR approver_id <> decided_by",
            name="ck_screening_disposition_four_eyes",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "hit_id"],
            ["screening_hit.tenant_id", "screening_hit.id"],
            name="fk_screening_disposition_hit",
        ),
        _user_fk("decided_by", "fk_screening_disposition_user"),
        _tenant_fk("screening_disposition"),
    )
    op.create_index(
        "ix_screening_disposition_hit",
        "screening_disposition",
        ["tenant_id", "hit_id", "decided_at"],
    )


def upgrade() -> None:
    _create_case_tables()
    _create_screening_tables()


def downgrade() -> None:
    for table in (
        "screening_disposition",
        "screening_hit",
        "screening_list_entry",
        "screening_list_version",
        "case_attachment",
        "case_closure",
        "case_sla",
    ):
        op.drop_table(table)
