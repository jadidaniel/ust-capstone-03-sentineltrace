"""Helpers for the guidance retrieval tests: the seed corpus path and a service over SQLite."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.modules.ai_gateway.service.corpus import load_corpus
from app.modules.ai_gateway.service.embedding import HashEmbedder
from app.modules.ai_gateway.service.guidance import GuidanceService

BACKEND_ROOT = Path(__file__).resolve().parents[2]
SEED_DIR = BACKEND_ROOT / "data" / "guidance"
GOLDEN = SEED_DIR / "golden.json"

DOC_TEMPLATE = "---\nid: {id}\ntitle: {title}\nsource: {source}\nlicence: {licence}\n---\n{body}\n"


def doc_bytes(
    doc_id: str = "doc-one",
    body: str = "Plain public guidance text.",
    source: str = "Test source",
    licence: str = "Test licence",
    title: str = "Title",
) -> bytes:
    return DOC_TEMPLATE.format(
        id=doc_id, title=title, source=source, licence=licence, body=body
    ).encode()


def make_service(
    engine: Engine, *, floor: float = 0.1, top_k: int = 3, embedder: HashEmbedder | None = None
) -> GuidanceService:
    return GuidanceService(
        lambda: Session(engine),
        embedder or HashEmbedder(),
        top_k=top_k,
        similarity_floor=floor,
    )


def indexed_seed_service(engine: Engine, **kwargs: object) -> GuidanceService:
    service = make_service(engine, **kwargs)  # type: ignore[arg-type]
    service.index(load_corpus(SEED_DIR))
    return service
