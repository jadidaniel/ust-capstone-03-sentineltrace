"""ORM models for guidance retrieval (FR-RAG-01, FR-RAG-03).

The corpus is public text (classes C0 and C1) and is shared by all tenants, so these tables
have no tenant column. A changed document is a new ``guidance_version`` row; old versions and
their chunks stay so a stored draft can still name the passage it was shown.

``EmbeddingType`` is ``vector(384)`` (pgvector) on PostgreSQL and a JSON list on SQLite, so the
test suite runs without PostgreSQL.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    String,
    Text,
    func,
    true,
)
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TypeDecorator, TypeEngine, UserDefinedType

from app.core.database import Base
from app.modules.ai_gateway.schemas.guidance import EMBEDDING_DIM


class PgVector(UserDefinedType[Any]):
    """The pgvector ``vector(n)`` column type, without needing the pgvector Python package."""

    cache_ok = True

    def __init__(self, dim: int) -> None:
        self.dim = dim

    def get_col_spec(self, **_kw: Any) -> str:  # noqa: ANN401
        return f"vector({self.dim})"


class EmbeddingType(TypeDecorator[list[float]]):
    impl = JSON
    cache_ok = True

    def load_dialect_impl(self, dialect: Dialect) -> TypeEngine[Any]:
        if dialect.name == "postgresql":
            return dialect.type_descriptor(PgVector(EMBEDDING_DIM))
        return dialect.type_descriptor(JSON())

    def process_bind_param(self, value: list[float] | None, dialect: Dialect) -> Any:  # noqa: ANN401
        if value is None:
            return None
        vector = [float(x) for x in value]
        if dialect.name == "postgresql":
            return "[" + ",".join(repr(x) for x in vector) + "]"
        return vector

    def process_result_value(self, value: Any, dialect: Dialect) -> list[float] | None:  # noqa: ANN401
        if value is None:
            return None
        if isinstance(value, str):
            return [float(x) for x in value.strip("[]").split(",") if x.strip()]
        return [float(x) for x in value]


class GuidanceDocument(Base):
    __tablename__ = "guidance_document"

    doc_id: Mapped[str] = mapped_column(String(96), primary_key=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class GuidanceVersion(Base):
    """One version of a document. ``is_current`` marks the one retrieval searches."""

    __tablename__ = "guidance_version"

    doc_id: Mapped[str] = mapped_column(
        ForeignKey("guidance_document.doc_id", name="fk_guidance_version_document"),
        primary_key=True,
    )
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    digest: Mapped[str] = mapped_column(String(64), nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    usage_terms: Mapped[str] = mapped_column(String(200), nullable=False)
    embedding_model: Mapped[str] = mapped_column(String(200), nullable=False)
    is_current: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint("version >= 1", name="ck_guidance_version_positive"),
        CheckConstraint("length(digest) = 64", name="ck_guidance_version_digest"),
        CheckConstraint("length(source) >= 1", name="ck_guidance_version_source"),
        CheckConstraint("length(usage_terms) >= 1", name="ck_guidance_version_usage_terms"),
    )


class GuidanceChunk(Base):
    __tablename__ = "guidance_chunk"

    doc_id: Mapped[str] = mapped_column(String(96), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    passage_id: Mapped[str] = mapped_column(String(120), primary_key=True)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[list[float]] = mapped_column(EmbeddingType(), nullable=False)

    __table_args__ = (
        ForeignKeyConstraint(
            ["doc_id", "version"],
            ["guidance_version.doc_id", "guidance_version.version"],
            name="fk_guidance_chunk_version",
        ),
    )
