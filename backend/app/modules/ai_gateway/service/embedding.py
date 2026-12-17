"""Embedders (FR-RAG-02). Local only: no call leaves the host.

``SentenceTransformerEmbedder`` loads a pinned model from a local directory with
``local_files_only`` and offline mode forced, so it cannot download or call out at runtime.
``HashEmbedder`` is a deterministic stand-in for tests; it is not a real model and its scores
say nothing about retrieval quality.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from app.modules.ai_gateway.schemas.guidance import EMBEDDING_DIM

_HEX40 = re.compile(r"^[0-9a-f]{40}$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_WORD = re.compile(r"[a-z0-9]+")
_STOP = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "that",
        "the",
        "to",
        "with",
    ]
)
BGE_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


class EmbedderConfigError(Exception):
    """The embedding model is not pinned or not usable. Names a setting, never a value."""


@dataclass(frozen=True)
class ModelPin:
    """Model identity: name, Hugging Face revision (commit) and SHA-256 of the weights file."""

    name: str
    revision: str
    digest: str
    directory: Path


def require_pin(
    name: str | None, revision: str | None, digest: str | None, directory: Path | None
) -> ModelPin:
    """Refuse an unpinned model (FR-RAG-02). Raises ``EmbedderConfigError``."""
    if not name or not name.strip():
        raise EmbedderConfigError("RAG_EMBEDDING_MODEL is required")
    if not revision or not _HEX40.match(revision):
        raise EmbedderConfigError("RAG_EMBEDDING_REVISION must be a 40-character commit hash")
    if not digest or not _HEX64.match(digest):
        raise EmbedderConfigError("RAG_EMBEDDING_DIGEST must be a SHA-256 hex digest")
    if directory is None:
        raise EmbedderConfigError("RAG_MODEL_DIR is required")
    return ModelPin(name.strip(), revision, digest, directory)


def weights_digest(directory: Path) -> str:
    """SHA-256 of the model weights file in ``directory``."""
    path = directory / "model.safetensors"
    if not path.is_file():
        raise EmbedderConfigError("RAG_MODEL_DIR does not hold model.safetensors")
    sha = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            sha.update(block)
    return sha.hexdigest()


class HashEmbedder:
    """Deterministic bag-of-words hashing embedder for tests. Not a real model."""

    dim = EMBEDDING_DIM

    def __init__(self, name: str = "fake-hash-embedder") -> None:
        self.name = name

    def _vector(self, text: str) -> list[float]:
        vector = [0.0] * self.dim
        for token in _WORD.findall(text.lower()):
            if token in _STOP:
                continue
            digest = hashlib.sha256(token.encode("utf-8")).digest()
            index = int.from_bytes(digest[:4], "big") % self.dim
            vector[index] += 1.0 if digest[4] % 2 == 0 else -1.0
        norm = math.sqrt(sum(x * x for x in vector))
        return [x / norm for x in vector] if norm else vector

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._vector(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vector(text)


class SentenceTransformerEmbedder:
    """BAAI/bge-small-en-v1.5 (or another pinned model) loaded from a local directory.

    The import is lazy so the default install and test run do not need sentence-transformers.
    The weights file digest is checked against the pin before the model is loaded.
    """

    def __init__(self, pin: ModelPin) -> None:
        if weights_digest(pin.directory) != pin.digest:
            raise EmbedderConfigError("model weights do not match RAG_EMBEDDING_DIGEST")
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
        try:
            from sentence_transformers import SentenceTransformer
        except ImportError:
            raise EmbedderConfigError(
                "sentence-transformers is not installed (pip install '.[rag]')"
            ) from None
        self.name = f"{pin.name}@{pin.revision}"
        self._model = SentenceTransformer(str(pin.directory), device="cpu", local_files_only=True)
        self.dim = int(self._model.get_sentence_embedding_dimension() or 0)
        if self.dim != EMBEDDING_DIM:
            raise EmbedderConfigError("embedding model dimension must be 384")

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        vectors = self._model.encode(list(texts), normalize_embeddings=True)
        return [[float(x) for x in v] for v in vectors]

    def embed_query(self, text: str) -> list[float]:
        vector = self._model.encode([BGE_QUERY_PREFIX + text], normalize_embeddings=True)[0]
        return [float(x) for x in vector]
