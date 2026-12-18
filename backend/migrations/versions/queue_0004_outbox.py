"""Transactional outbox for the job queue (ADR-004).

Revision ID: queue_0004
Revises: rag_0003
Create Date: 2026-12-18
Reversible: yes

Expand step only: one new table. Job state stays in ``sar_job`` (status, attempts, lease),
which already holds what ADR-004 asks of the ``job`` table.

- ``queue_outbox``: messages written in the same transaction as the state change and relayed to
  the broker in ``seq`` order per aggregate. ``dedupe_key`` is unique so a repeated write of the
  same message finds the first row.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "queue_0004"
down_revision: str | None = "cases_scr_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "queue_outbox",
        sa.Column(
            "seq",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column("tenant_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("aggregate_type", sa.String(32), nullable=False),
        sa.Column("aggregate_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("queue", sa.String(32), nullable=False),
        sa.Column("task", sa.String(96), nullable=False),
        sa.Column("payload", sa.Text(), nullable=False),
        sa.Column("dedupe_key", sa.String(160), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("seq", name="pk_queue_outbox"),
        sa.UniqueConstraint("dedupe_key", name="uq_queue_outbox_dedupe_key"),
    )
    op.create_index(
        "ix_queue_outbox_aggregate_type_aggregate_id",
        "queue_outbox",
        ["aggregate_type", "aggregate_id"],
    )
    # The relay scans only unpublished rows. A partial index keeps that scan small on PostgreSQL.
    op.create_index(
        "ix_queue_outbox_pending",
        "queue_outbox",
        ["seq"],
        postgresql_where=sa.text("published_at IS NULL"),
        sqlite_where=sa.text("published_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_table("queue_outbox")
