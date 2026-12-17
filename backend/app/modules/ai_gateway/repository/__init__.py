"""Persistence for the guidance corpus and similarity search (FR-RAG-03).

PostgreSQL ranks with pgvector's cosine distance operator. SQLite (tests) ranks in Python.
Both return the same ``Hit`` rows, best first, current versions only.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.ai_gateway.models import GuidanceChunk, GuidanceDocument, GuidanceVersion


@dataclass(frozen=True)
class Hit:
    doc_id: str
    version: int
    passage_id: str
    title: str
    source: str
    usage_terms: str
    text: str
    score: float


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


class GuidanceRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def current_version(self, doc_id: str) -> GuidanceVersion | None:
        return self._session.scalars(
            select(GuidanceVersion).where(
                GuidanceVersion.doc_id == doc_id, GuidanceVersion.is_current.is_(True)
            )
        ).first()

    def latest_version_no(self, doc_id: str) -> int:
        return (
            self._session.scalar(
                select(sa.func.max(GuidanceVersion.version)).where(GuidanceVersion.doc_id == doc_id)
            )
            or 0
        )

    def add_version(
        self,
        *,
        doc_id: str,
        title: str,
        version: int,
        digest: str,
        source: str,
        usage_terms: str,
        embedding_model: str,
        chunks: Sequence[tuple[str, int, str, list[float]]],
    ) -> None:
        """Insert a new current version with its chunks; older versions stop being current."""
        document = self._session.get(GuidanceDocument, doc_id)
        if document is None:
            self._session.add(GuidanceDocument(doc_id=doc_id, title=title))
        else:
            document.title = title
        self._session.flush()
        for old in self._session.scalars(
            select(GuidanceVersion).where(
                GuidanceVersion.doc_id == doc_id, GuidanceVersion.is_current.is_(True)
            )
        ):
            old.is_current = False
        self._session.add(
            GuidanceVersion(
                doc_id=doc_id,
                version=version,
                digest=digest,
                source=source,
                usage_terms=usage_terms,
                embedding_model=embedding_model,
                is_current=True,
            )
        )
        self._session.flush()
        for passage_id, ordinal, text, vector in chunks:
            self._session.add(
                GuidanceChunk(
                    doc_id=doc_id,
                    version=version,
                    passage_id=passage_id,
                    ordinal=ordinal,
                    text=text,
                    embedding=vector,
                )
            )
        self._session.flush()

    def search(self, query: Sequence[float], limit: int) -> list[Hit]:
        """Best ``limit`` current chunks by cosine similarity, highest first."""
        base = (
            select(GuidanceChunk, GuidanceVersion, GuidanceDocument)
            .join(
                GuidanceVersion,
                sa.and_(
                    GuidanceVersion.doc_id == GuidanceChunk.doc_id,
                    GuidanceVersion.version == GuidanceChunk.version,
                ),
            )
            .join(GuidanceDocument, GuidanceDocument.doc_id == GuidanceChunk.doc_id)
            .where(GuidanceVersion.is_current.is_(True))
        )
        if self._session.get_bind().dialect.name == "postgresql":
            distance = GuidanceChunk.embedding.op("<=>", return_type=sa.Float)(list(query))
            rows = self._session.execute(
                base.add_columns((1 - distance).label("score")).order_by(distance).limit(limit)
            ).all()
            return [_hit(c, v, d, float(score)) for c, v, d, score in rows]
        scored = [
            (cosine(query, chunk.embedding), chunk, version, document)
            for chunk, version, document in self._session.execute(base).all()
        ]
        scored.sort(key=lambda item: (-item[0], item[1].passage_id))
        return [_hit(c, v, d, s) for s, c, v, d in scored[:limit]]


def _hit(
    chunk: GuidanceChunk, version: GuidanceVersion, document: GuidanceDocument, score: float
) -> Hit:
    return Hit(
        doc_id=chunk.doc_id,
        version=chunk.version,
        passage_id=chunk.passage_id,
        title=document.title,
        source=version.source,
        usage_terms=version.usage_terms,
        text=chunk.text,
        score=score,
    )
