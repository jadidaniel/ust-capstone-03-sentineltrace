"""Detection: rule versions, findings and alert details (MVP-1: FR-DET-01..03, FR-DET-05).

Revision ID: det_0004
Revises: rag_0003
Create Date: 2026-12-18
Reversible: yes

Expand step only: three new tables, no change to existing tables or data. The ``alert`` table
from revision 0001 is reused (a case points at it); ``alert_detail`` holds what detection adds.

- ``rule_version``: versioned rule parameters. Four-eyes is a check constraint
  (``approved_by <> author_id``) and at most one version per rule is active (partial unique index).
- ``alert_detail``: typology, window and the union of the cited txn_ids for one alert.
- ``finding``: one typology result with the rule version that produced it and its txn_ids with
  per-transaction timestamps. Unique on a fingerprint so a re-run adds nothing.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "det_0004"
down_revision: str | None = "ing_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RULE_KEYS = ("structuring", "velocity", "card_data_exposure")
RULE_STATUSES = ("draft", "active", "superseded")
SEVERITIES = ("low", "medium", "high")
ALERT_STATUSES = ("open",)


def _uuid() -> sa.Uuid:
    return sa.Uuid(as_uuid=True)


def _now() -> sa.TextClause:
    return sa.text("CURRENT_TIMESTAMP")


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN (" + ", ".join(f"'{value}'" for value in values) + ")"


def upgrade() -> None:
    op.create_table(
        "rule_version",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("tenant_id", _uuid(), nullable=False),
        sa.Column("rule_key", sa.String(32), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("params", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("is_baseline", sa.Boolean(), nullable=False),
        sa.Column("author_id", _uuid(), nullable=True),
        sa.Column("approved_by", _uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_rule_version"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_rule_version_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id", "rule_key", "version_no", name="uq_rule_version_tenant_key_number"
        ),
        sa.CheckConstraint(_in("rule_key", RULE_KEYS), name="ck_rule_version_rule_key"),
        sa.CheckConstraint(_in("status", RULE_STATUSES), name="ck_rule_version_status"),
        sa.CheckConstraint("version_no >= 1", name="ck_rule_version_number_positive"),
        sa.CheckConstraint(
            "approved_by IS NULL OR author_id IS NULL OR approved_by <> author_id",
            name="ck_rule_version_four_eyes",
        ),
        sa.CheckConstraint(
            "status = 'draft' OR is_baseline = true OR approved_by IS NOT NULL",
            name="ck_rule_version_approved",
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"], name="fk_rule_version_tenant"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "author_id"],
            ["app_user.tenant_id", "app_user.id"],
            name="fk_rule_version_author",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "approved_by"],
            ["app_user.tenant_id", "app_user.id"],
            name="fk_rule_version_approver",
        ),
    )
    active_only = sa.text("status = 'active'")
    op.create_index(
        "uq_rule_version_one_active",
        "rule_version",
        ["tenant_id", "rule_key"],
        unique=True,
        sqlite_where=active_only,
        postgresql_where=active_only,
    )

    op.create_table(
        "alert_detail",
        sa.Column("alert_id", _uuid(), nullable=False),
        sa.Column("tenant_id", _uuid(), nullable=False),
        sa.Column("account_id", _uuid(), nullable=False),
        sa.Column("account_ref", sa.String(64), nullable=False),
        sa.Column("typology", sa.String(32), nullable=False),
        sa.Column("severity", sa.String(8), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("window_start", sa.String(32), nullable=False),
        sa.Column("window_end", sa.String(32), nullable=False),
        sa.Column("txn_ids", sa.JSON(), nullable=False),
        sa.Column("timestamps", sa.JSON(), nullable=False),
        sa.Column("finding_count", sa.Integer(), nullable=False),
        sa.Column("rule_version", sa.String(64), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.PrimaryKeyConstraint("alert_id", name="pk_alert_detail"),
        sa.CheckConstraint(_in("severity", SEVERITIES), name="ck_alert_detail_severity"),
        sa.CheckConstraint(_in("status", ALERT_STATUSES), name="ck_alert_detail_status"),
        sa.CheckConstraint("finding_count >= 1", name="ck_alert_detail_finding_count"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"], name="fk_alert_detail_tenant"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "alert_id"], ["alert.tenant_id", "alert.id"], name="fk_alert_detail_alert"
        ),
    )
    op.create_index(
        "ix_alert_detail_tenant_id_account_id_typology",
        "alert_detail",
        ["tenant_id", "account_id", "typology"],
    )
    op.create_index("ix_alert_detail_tenant_id_severity", "alert_detail", ["tenant_id", "severity"])

    op.create_table(
        "finding",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("tenant_id", _uuid(), nullable=False),
        sa.Column("alert_id", _uuid(), nullable=False),
        sa.Column("rule_version_id", _uuid(), nullable=False),
        sa.Column("rule_version", sa.String(64), nullable=False),
        sa.Column("batch_id", sa.String(64), nullable=True),
        sa.Column("account_id", _uuid(), nullable=False),
        sa.Column("typology", sa.String(32), nullable=False),
        sa.Column("severity", sa.String(8), nullable=False),
        sa.Column("txn_ids", sa.JSON(), nullable=False),
        sa.Column("timestamps", sa.JSON(), nullable=False),
        sa.Column("first_ts", sa.String(32), nullable=False),
        sa.Column("last_ts", sa.String(32), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.PrimaryKeyConstraint("id", name="pk_finding"),
        sa.UniqueConstraint("tenant_id", "fingerprint", name="uq_finding_tenant_fingerprint"),
        sa.CheckConstraint(_in("severity", SEVERITIES), name="ck_finding_severity"),
        sa.CheckConstraint("length(fingerprint) = 64", name="ck_finding_fingerprint_length"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"], name="fk_finding_tenant"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "alert_id"], ["alert.tenant_id", "alert.id"], name="fk_finding_alert"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "rule_version_id"],
            ["rule_version.tenant_id", "rule_version.id"],
            name="fk_finding_rule_version",
        ),
    )
    op.create_index("ix_finding_tenant_id_alert_id", "finding", ["tenant_id", "alert_id"])


def downgrade() -> None:
    op.drop_table("finding")
    op.drop_table("alert_detail")
    op.drop_index("uq_rule_version_one_active", table_name="rule_version")
    op.drop_table("rule_version")
