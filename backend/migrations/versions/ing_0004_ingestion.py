"""Ingestion tables: account, batch, ledger transaction, quarantine, idempotency (S1.1).

Revision ID: ing_0004
Revises: rag_0003
Create Date: 2026-12-18
Reversible: yes

Expand step only: five new tables, no change to existing data (DEPLOYMENT section 4).
No column holds a raw card, IBAN or identity-document number: an account reference is a
synthetic ledger id or an HMAC token, and quarantine rows keep the rule code, never the value.
Constraint names match the ORM models in modules/ingestion/models.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "ing_0004"
down_revision: str | None = "rag_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BATCH_STATUSES = ("completed", "completed_with_quarantine", "rejected")
SOURCE_KINDS = ("csv", "parquet", "rest")
REF_KINDS = ("ledger", "token")


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN (" + ", ".join(f"'{value}'" for value in values) + ")"


def _uuid() -> sa.Uuid:
    return sa.Uuid(as_uuid=True)


def _now() -> sa.TextClause:
    return sa.text("CURRENT_TIMESTAMP")


def _tenant_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"], name=f"fk_{table}_tenant")


def _created_at() -> sa.Column[sa.DateTime]:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()
    )


def upgrade() -> None:
    op.create_table(
        "account",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("tenant_id", _uuid(), nullable=False),
        sa.Column("external_ref", sa.String(64), nullable=False),
        sa.Column("ref_kind", sa.String(10), nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name="pk_account"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_account_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "external_ref", name="uq_account_tenant_id_external_ref"),
        sa.CheckConstraint(_in("ref_kind", REF_KINDS), name="ck_account_ref_kind"),
        _tenant_fk("account"),
    )

    op.create_table(
        "ingestion_batch",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("tenant_id", _uuid(), nullable=False),
        sa.Column("source", sa.String(64), nullable=False),
        sa.Column("source_kind", sa.String(10), nullable=False),
        sa.Column("schema_version", sa.String(16), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("content_sha256", sa.String(64), nullable=False),
        sa.Column("rows_total", sa.Integer(), nullable=False),
        sa.Column("rows_loaded", sa.Integer(), nullable=False),
        sa.Column("rows_duplicate", sa.Integer(), nullable=False),
        sa.Column("rows_quarantined", sa.Integer(), nullable=False),
        sa.Column("report", sa.JSON(), nullable=False),
        sa.Column("created_by_id", _uuid(), nullable=True),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name="pk_ingestion_batch"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_ingestion_batch_tenant_id_id"),
        sa.CheckConstraint(_in("status", BATCH_STATUSES), name="ck_ingestion_batch_status"),
        sa.CheckConstraint(_in("source_kind", SOURCE_KINDS), name="ck_ingestion_batch_source_kind"),
        _tenant_fk("ingestion_batch"),
    )
    op.create_index(
        "ix_ingestion_batch_tenant_id_created_at", "ingestion_batch", ["tenant_id", "created_at"]
    )

    op.create_table(
        "ledger_transaction",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("tenant_id", _uuid(), nullable=False),
        sa.Column("batch_id", _uuid(), nullable=False),
        sa.Column("account_id", _uuid(), nullable=False),
        sa.Column("txn_id", sa.String(64), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("occurred_text", sa.String(40), nullable=False),
        sa.Column("txn_type", sa.String(20), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("channel", sa.String(20), nullable=False),
        sa.Column("counterparty", sa.String(200), nullable=False),
        sa.Column("memo", sa.String(500), nullable=False),
        sa.Column("row_hash", sa.String(64), nullable=False),
        sa.Column("source", sa.String(64), nullable=False),
        sa.Column("schema_version", sa.String(16), nullable=False),
        sa.Column("loaded_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.PrimaryKeyConstraint("id", name="pk_ledger_transaction"),
        sa.UniqueConstraint("tenant_id", "txn_id", name="uq_ledger_transaction_tenant_id_txn_id"),
        sa.CheckConstraint("amount_minor > 0", name="ck_ledger_transaction_amount_positive"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "batch_id"],
            ["ingestion_batch.tenant_id", "ingestion_batch.id"],
            name="fk_ledger_transaction_batch",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "account_id"],
            ["account.tenant_id", "account.id"],
            name="fk_ledger_transaction_account",
        ),
        _tenant_fk("ledger_transaction"),
    )
    op.create_index(
        "ix_ledger_transaction_tenant_id_account_id_occurred_at",
        "ledger_transaction",
        ["tenant_id", "account_id", "occurred_at"],
    )
    op.create_index(
        "ix_ledger_transaction_tenant_id_batch_id",
        "ledger_transaction",
        ["tenant_id", "batch_id"],
    )

    op.create_table(
        "ingestion_quarantine",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("tenant_id", _uuid(), nullable=False),
        sa.Column("batch_id", _uuid(), nullable=False),
        sa.Column("row_number", sa.Integer(), nullable=False),
        sa.Column("field", sa.String(64), nullable=False),
        sa.Column("rule", sa.String(64), nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name="pk_ingestion_quarantine"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "batch_id"],
            ["ingestion_batch.tenant_id", "ingestion_batch.id"],
            name="fk_ingestion_quarantine_batch",
        ),
        _tenant_fk("ingestion_quarantine"),
    )
    op.create_index(
        "ix_ingestion_quarantine_tenant_id_batch_id",
        "ingestion_quarantine",
        ["tenant_id", "batch_id"],
    )

    op.create_table(
        "ingestion_idempotency",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("tenant_id", _uuid(), nullable=False),
        sa.Column("key", sa.String(128), nullable=False),
        sa.Column("request_sha256", sa.String(64), nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=False),
        sa.Column("response", sa.JSON(), nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name="pk_ingestion_idempotency"),
        sa.UniqueConstraint("tenant_id", "key", name="uq_ingestion_idempotency_tenant_id_key"),
        _tenant_fk("ingestion_idempotency"),
    )


def downgrade() -> None:
    op.drop_table("ingestion_idempotency")
    op.drop_index("ix_ingestion_quarantine_tenant_id_batch_id", table_name="ingestion_quarantine")
    op.drop_table("ingestion_quarantine")
    op.drop_index("ix_ledger_transaction_tenant_id_batch_id", table_name="ledger_transaction")
    op.drop_index(
        "ix_ledger_transaction_tenant_id_account_id_occurred_at", table_name="ledger_transaction"
    )
    op.drop_table("ledger_transaction")
    op.drop_index("ix_ingestion_batch_tenant_id_created_at", table_name="ingestion_batch")
    op.drop_table("ingestion_batch")
    op.drop_table("account")
