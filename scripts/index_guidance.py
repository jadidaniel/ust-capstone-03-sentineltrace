"""Index the guidance corpus into the database with the pinned local embedding model.

Run by hand or from a deploy job, after ``alembic upgrade head`` and
``scripts/fetch_embedding_model.py``. Reads the same RAG_* and DATABASE_* settings as the
service. An unchanged file keeps its version; a changed file creates the next one.

Usage: python scripts/index_guidance.py [corpus_dir]
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from sqlalchemy.orm import Session  # noqa: E402

from app.core.database import database_url, make_engine  # noqa: E402
from app.core.settings import Settings  # noqa: E402
from app.modules.ai_gateway.service.corpus import load_corpus  # noqa: E402
from app.modules.ai_gateway.service.embedding import (  # noqa: E402
    SentenceTransformerEmbedder,
    require_pin,
)
from app.modules.ai_gateway.service.guidance import GuidanceService  # noqa: E402


def main() -> int:
    settings = Settings()
    corpus = Path(sys.argv[1]) if len(sys.argv) > 1 else settings.rag_corpus_dir
    if corpus is None:
        print("pass a corpus directory or set RAG_CORPUS_DIR", file=sys.stderr)
        return 2
    pin = require_pin(
        settings.rag_embedding_model,
        settings.rag_embedding_revision,
        settings.rag_embedding_digest,
        settings.rag_model_dir,
    )
    engine = make_engine(database_url(settings))
    service = GuidanceService(lambda: Session(engine), SentenceTransformerEmbedder(pin))
    versions = service.index(load_corpus(corpus))
    for doc_id, version in sorted(versions.items()):
        print(f"{doc_id}: version {version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
