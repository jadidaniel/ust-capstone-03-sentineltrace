"""Guidance retrieval service (FR-RAG-01 to FR-RAG-06, ADR-007).

Retrieval lives inside the ai_gateway module. It makes no model call: it embeds a fixed query
phrase with the local embedder and ranks stored chunks. Retrieved text is untrusted data:

- the query comes only from the closed vocabulary in ``schemas.guidance`` (FR-RAG-06);
- text is masked with the gateway scrubbers before it leaves this service;
- when the text goes into a drafting prompt it travels as a gateway document, so P09 (document
  ACL and tenant) and P10 (spotlighting) run on it again inside the guardrail pipeline.

It is never a source of transaction IDs, amounts or timestamps: the grounding gate checks drafts
against the ledger only.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from sqlalchemy.orm import Session

from app.modules.ai_gateway.guardrails.middleware import (
    _scrub_card_gov,
    _scrub_email_phone,
    _scrub_secrets,
)
from app.modules.ai_gateway.repository import GuidanceRepository, Hit
from app.modules.ai_gateway.schemas.guidance import (
    DEFAULT_FINDING_TYPE,
    EMBEDDING_DIM,
    Embedder,
    GuidancePassage,
    GuidanceResult,
    build_query_text,
    canonical_typology,
)
from app.modules.ai_gateway.service.corpus import CorpusDocument, chunk_document
from app.modules.ai_gateway.service.embedding import EmbedderConfigError


def scrub(text: str) -> str:
    """Mask cards, government IDs, emails, phones and secrets with the existing scrubbers."""
    text, _ = _scrub_card_gov(text)
    text, _emails, _phones = _scrub_email_phone(text)
    text, _ = _scrub_secrets(text)
    return text


class GuidanceService:
    def __init__(
        self,
        session_factory: Callable[[], Session],
        embedder: Embedder,
        *,
        top_k: int = 4,
        similarity_floor: float = 0.30,
    ) -> None:
        if embedder.dim != EMBEDDING_DIM:
            raise EmbedderConfigError("embedding model dimension must be 384")
        if top_k < 1:
            raise ValueError("top_k must be at least 1")
        self._session_factory = session_factory
        self._embedder = embedder
        self._top_k = top_k
        self._floor = similarity_floor

    # ------------------------------------------------------------------ indexing (FR-RAG-01)

    def index(self, documents: Sequence[CorpusDocument]) -> dict[str, int]:
        """Index documents. Returns doc_id -> version now current.

        An unchanged file (same digest, same embedding model) keeps its version. A changed
        file, or a new embedding model, creates the next version. A document missing source
        or licence terms is refused before anything is written.
        """
        for document in documents:
            if not document.source.strip() or not document.usage_terms.strip():
                raise ValueError("a corpus document needs a source and licence terms")
        result: dict[str, int] = {}
        with self._session_factory() as session:
            repo = GuidanceRepository(session)
            for document in documents:
                current = repo.current_version(document.doc_id)
                if (
                    current is not None
                    and current.digest == document.digest
                    and current.embedding_model == self._embedder.name
                ):
                    result[document.doc_id] = current.version
                    continue
                chunks = chunk_document(document)
                vectors = self._embedder.embed_documents([c.text for c in chunks])
                version = repo.latest_version_no(document.doc_id) + 1
                repo.add_version(
                    doc_id=document.doc_id,
                    title=document.title,
                    version=version,
                    digest=document.digest,
                    source=document.source,
                    usage_terms=document.usage_terms,
                    embedding_model=self._embedder.name,
                    chunks=[
                        (c.passage_id, c.ordinal, c.text, v)
                        for c, v in zip(chunks, vectors, strict=True)
                    ],
                )
                result[document.doc_id] = version
            session.commit()
        return result

    # ------------------------------------------------------------------ retrieval (FR-RAG-04)

    def retrieve(
        self, typologies: Sequence[str], finding_type: str = DEFAULT_FINDING_TYPE
    ) -> GuidanceResult:
        queries: list[str] = []
        for value in typologies:
            if canonical_typology(value) is None:
                continue  # not in the closed vocabulary: dropped, never embedded
            text = build_query_text(value, finding_type)
            if text is not None and text not in queries:
                queries.append(text)
        if not queries:
            return GuidanceResult("no_query")
        best: dict[tuple[str, int, str], Hit] = {}
        with self._session_factory() as session:
            repo = GuidanceRepository(session)
            for text in queries:
                for hit in repo.search(self._embedder.embed_query(text), self._top_k):
                    key = (hit.doc_id, hit.version, hit.passage_id)
                    if hit.score >= self._floor and (
                        key not in best or hit.score > best[key].score
                    ):
                        best[key] = hit
        ranked = sorted(best.values(), key=lambda h: (-h.score, h.passage_id))[: self._top_k]
        if not ranked:
            return GuidanceResult("below_floor")
        return GuidanceResult(
            "used",
            tuple(
                GuidancePassage(
                    doc_id=h.doc_id,
                    version=h.version,
                    passage_id=h.passage_id,
                    title=h.title,
                    source=h.source,
                    usage_terms=h.usage_terms,
                    text=scrub(h.text),
                    score=round(h.score, 4),
                )
                for h in ranked
            ),
        )
