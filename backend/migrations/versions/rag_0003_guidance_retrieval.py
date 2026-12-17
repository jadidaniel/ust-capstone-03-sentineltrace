"""Guidance retrieval corpus, vectors and per-draft guidance record (MVP-1: FR-RAG-01, 03, 07).

Revision ID: rag_0003
Revises: sar_0002
Create Date: 2026-12-17
Reversible: yes

Expand step only: five new tables, no change to existing tables or data.

- ``guidance_document``, ``guidance_version``, ``guidance_chunk``: public corpus (classes C0 and
  C1) with source, licence terms (column usage_terms), SHA-256 digest per version, one embedding
  per chunk.
  On PostgreSQL the embedding is ``vector(384)`` (pgvector; the extension is created here and
  needs a role allowed to do so). On SQLite it is a JSON list, so tests run without PostgreSQL.
- ``sar_draft_guidance``, ``sar_draft_guidance_passage``: whether guidance was added to a
  draft's prompt and which document, version and passage IDs were shown.

``requires_compliance_hitl = true`` stays enforced on ``sar_draft``; nothing here touches it.
The downgrade drops the tables and leaves the ``vector`` extension installed.
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.types import UserDefinedType

revision: str = "rag_0003"
down_revision: str | None = "sar_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EMBEDDING_DIM = 384
GUIDANCE_STATUSES = ("used", "below_floor", "no_query", "not_configured", "unavailable")


class _Vector(UserDefinedType[Any]):
    cache_ok = True

    def get_col_spec(self, **_kw: Any) -> str:  # noqa: ANN401
        return f"vector({EMBEDDING_DIM})"


def _uuid() -> sa.Uuid:
    return sa.Uuid(as_uuid=True)


def _now() -> sa.TextClause:
    return sa.text("CURRENT_TIMESTAMP")


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN (" + ", ".join(f"'{value}'" for value in values) + ")"


def upgrade() -> None:
    postgres = op.get_bind().dialect.name == "postgresql"
    if postgres:
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    embedding_type: Any = _Vector() if postgres else sa.JSON()

    op.create_table(
        "guidance_document",
        sa.Column("doc_id", sa.String(96), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.PrimaryKeyConstraint("doc_id", name="pk_guidance_document"),
    )
    op.create_table(
        "guidance_version",
        sa.Column("doc_id", sa.String(96), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("usage_terms", sa.String(200), nullable=False),
        sa.Column("embedding_model", sa.String(200), nullable=False),
        sa.Column("is_current", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.PrimaryKeyConstraint("doc_id", "version", name="pk_guidance_version"),
        sa.CheckConstraint("version >= 1", name="ck_guidance_version_positive"),
        sa.CheckConstraint("length(digest) = 64", name="ck_guidance_version_digest"),
        sa.CheckConstraint("length(source) >= 1", name="ck_guidance_version_source"),
        sa.CheckConstraint("length(usage_terms) >= 1", name="ck_guidance_version_usage_terms"),
        sa.ForeignKeyConstraint(
            ["doc_id"], ["guidance_document.doc_id"], name="fk_guidance_version_document"
        ),
    )
    op.create_table(
        "guidance_chunk",
        sa.Column("doc_id", sa.String(96), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("passage_id", sa.String(120), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("embedding", embedding_type, nullable=False),
        sa.PrimaryKeyConstraint("doc_id", "version", "passage_id", name="pk_guidance_chunk"),
        sa.ForeignKeyConstraint(
            ["doc_id", "version"],
            ["guidance_version.doc_id", "guidance_version.version"],
            name="fk_guidance_chunk_version",
        ),
    )
    if postgres:
        op.execute(
            "CREATE INDEX ix_guidance_chunk_embedding ON guidance_chunk "
            "USING hnsw (embedding vector_cosine_ops)"
        )

    op.create_table(
        "sar_draft_guidance",
        sa.Column("draft_id", _uuid(), nullable=False),
        sa.Column("tenant_id", _uuid(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.PrimaryKeyConstraint("draft_id", name="pk_sar_draft_guidance"),
        sa.CheckConstraint(_in("status", GUIDANCE_STATUSES), name="ck_sar_draft_guidance_status"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"], name="fk_sar_draft_guidance_tenant"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "draft_id"],
            ["sar_draft.tenant_id", "sar_draft.id"],
            name="fk_sar_draft_guidance_draft",
        ),
    )
    op.create_table(
        "sar_draft_guidance_passage",
        sa.Column("draft_id", _uuid(), nullable=False),
        sa.Column("doc_id", sa.String(96), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("passage_id", sa.String(120), nullable=False),
        sa.PrimaryKeyConstraint(
            "draft_id", "doc_id", "version", "passage_id", name="pk_sar_draft_guidance_passage"
        ),
        sa.ForeignKeyConstraint(
            ["draft_id"], ["sar_draft_guidance.draft_id"], name="fk_sar_guidance_passage_draft"
        ),
    )


def downgrade() -> None:
    op.drop_table("sar_draft_guidance_passage")
    op.drop_table("sar_draft_guidance")
    op.drop_table("guidance_chunk")
    op.drop_table("guidance_version")
    op.drop_table("guidance_document")
