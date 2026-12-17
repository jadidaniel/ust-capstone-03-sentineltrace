"""Retrieval evaluation: recall@k on the golden set (FR-RAG-08).

    python scripts/eval_retrieval.py --fake         # deterministic hash embedder, in memory
    python scripts/eval_retrieval.py --real         # pinned model from RAG_* settings, in memory

``--fake`` is for checking the harness only: the hash embedder is not a language model and its
recall says nothing about retrieval quality. Only ``--real`` (run by hand, after
``scripts/fetch_embedding_model.py``) gives a result for the release record. Both index the
corpus into a throwaway in-memory SQLite database; no production data is touched and no
network call is made.

Usage: python scripts/eval_retrieval.py (--fake | --real) [--k 3] [--corpus DIR] [--golden FILE]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))

from sqlalchemy.orm import Session  # noqa: E402

from app.core.database import make_engine  # noqa: E402
from app.modules.ai_gateway.models import (  # noqa: E402
    GuidanceChunk,
    GuidanceDocument,
    GuidanceVersion,
)
from app.modules.ai_gateway.service.corpus import load_corpus  # noqa: E402
from app.modules.ai_gateway.service.embedding import (  # noqa: E402
    HashEmbedder,
    SentenceTransformerEmbedder,
    require_pin,
)
from app.modules.ai_gateway.service.guidance import GuidanceService  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--fake", action="store_true")
    mode.add_argument("--real", action="store_true")
    parser.add_argument("--k", type=int, default=3)
    parser.add_argument("--corpus", type=Path, default=BACKEND / "data" / "guidance")
    parser.add_argument("--golden", type=Path, default=BACKEND / "data" / "guidance" / "golden.json")
    args = parser.parse_args()

    if args.real:
        from app.core.settings import Settings

        s = Settings()
        embedder = SentenceTransformerEmbedder(
            require_pin(
                s.rag_embedding_model, s.rag_embedding_revision, s.rag_embedding_digest, s.rag_model_dir
            )
        )
    else:
        embedder = HashEmbedder()

    engine = make_engine("sqlite://")
    for table in (GuidanceDocument, GuidanceVersion, GuidanceChunk):
        table.__table__.create(engine)  # type: ignore[attr-defined]
    service = GuidanceService(
        lambda: Session(engine), embedder, top_k=args.k, similarity_floor=-1.0
    )
    service.index(load_corpus(args.corpus))

    cases = json.loads(args.golden.read_text(encoding="utf-8"))["cases"]
    hits = 0
    for case in cases:
        got = [p.passage_id for p in service.retrieve([case["typology"]]).passages]
        found = bool(set(got) & set(case["expected"]))
        hits += found
        print(f"{'ok  ' if found else 'MISS'} {case['typology']:<20} -> {', '.join(got)}")
    label = "REAL MODEL" if args.real else "FAKE HASH EMBEDDER (not a real-model result)"
    print(f"\nrecall@{args.k} = {hits}/{len(cases)} = {hits / len(cases):.2f}   [{label}]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
