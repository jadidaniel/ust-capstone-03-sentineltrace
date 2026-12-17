"""Download the pinned embedding model once, by hand, into RAG_MODEL_DIR (ADR-007, FR-RAG-02).

A human runs this (needs internet and ``pip install huggingface_hub``). The service never
downloads weights at runtime: it loads this directory with ``local_files_only``. Nothing in the
test suite runs this script.

Usage:
    python scripts/fetch_embedding_model.py --revision <40-char commit hash> [--dir models/bge-small-en-v1.5]

Find the commit hash on the model page (Files and versions -> History). After the download the
script prints the SHA-256 of ``model.safetensors``. Put the name, revision and digest into
RAG_EMBEDDING_MODEL, RAG_EMBEDDING_REVISION and RAG_EMBEDDING_DIGEST; the service refuses to
start retrieval without all three, and refuses weights that do not match the digest.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
from pathlib import Path

DEFAULT_REPO = "BAAI/bge-small-en-v1.5"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", default=DEFAULT_REPO)
    parser.add_argument("--revision", required=True, help="40-character commit hash (not a branch)")
    parser.add_argument("--dir", type=Path, default=Path("models/bge-small-en-v1.5"))
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9a-f]{40}", args.revision):
        print("--revision must be a 40-character commit hash", file=sys.stderr)
        return 2
    try:
        from huggingface_hub import snapshot_download
    except ImportError:
        print("huggingface_hub is not installed: pip install huggingface_hub", file=sys.stderr)
        return 2
    target = snapshot_download(
        repo_id=args.repo,
        revision=args.revision,
        local_dir=str(args.dir),
        allow_patterns=["*.json", "*.txt", "*.safetensors", "1_Pooling/*", "modules.json"],
    )
    weights = Path(target) / "model.safetensors"
    if not weights.is_file():
        print("model.safetensors was not downloaded", file=sys.stderr)
        return 1
    sha = hashlib.sha256()
    with weights.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            sha.update(block)
    print(f"RAG_EMBEDDING_MODEL={args.repo}")
    print(f"RAG_EMBEDDING_REVISION={args.revision}")
    print(f"RAG_EMBEDDING_DIGEST={sha.hexdigest()}")
    print(f"RAG_MODEL_DIR={Path(target).resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
