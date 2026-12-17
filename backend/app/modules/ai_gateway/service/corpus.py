"""Corpus loader and chunker (FR-RAG-01).

A corpus file is Markdown with a small header block::

    ---
    id: typology-structuring
    title: Structuring
    source: <where the text comes from>
    licence: <licence that allows use>
    ---
    Paragraphs of public guidance text.

A file without ``id``, ``title``, ``source`` or ``licence`` is refused. The SHA-256 digest is of
the file bytes, so any change makes a new version when the document is indexed. Hidden HTML
comments are removed (P10 ``sanitize_policy_text``) before chunking. Only public text (classes
C0 and C1) belongs here: no customer, account or case data.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from app.modules.ai_gateway.guardrails.l3_rag import sanitize_policy_text
from app.modules.ai_gateway.guardrails.middleware import GuardrailViolation

REQUIRED_FIELDS = ("id", "title", "source", "licence")
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,94}$")
MAX_CHUNK_CHARS = 700


class CorpusError(Exception):
    """A corpus file was refused. The message names the file and the rule, never the content."""


@dataclass(frozen=True)
class CorpusDocument:
    doc_id: str
    title: str
    source: str
    usage_terms: str  # the document's licence, from the ``licence`` header field
    digest: str
    text: str


@dataclass(frozen=True)
class CorpusChunk:
    passage_id: str
    ordinal: int
    text: str


def parse_document(raw: bytes, *, name: str = "document") -> CorpusDocument:
    try:
        content = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise CorpusError(f"{name}: not valid UTF-8") from None
    lines = content.splitlines()
    if not lines or lines[0].strip() != "---":
        raise CorpusError(f"{name}: missing header block")
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    except StopIteration:
        raise CorpusError(f"{name}: header block is not closed") from None
    header: dict[str, str] = {}
    for line in lines[1:end]:
        key, sep, value = line.partition(":")
        if sep and key.strip():
            header[key.strip().lower()] = value.strip()
    for required in REQUIRED_FIELDS:
        if not header.get(required):
            raise CorpusError(f"{name}: header field '{required}' is required")
    if not _ID_RE.match(header["id"]):
        raise CorpusError(f"{name}: header field 'id' has an invalid form")
    try:
        body, _removed = sanitize_policy_text("\n".join(lines[end + 1 :]))
    except GuardrailViolation:
        raise CorpusError(f"{name}: body contains control characters") from None
    body = body.strip()
    if not body:
        raise CorpusError(f"{name}: body is empty")
    return CorpusDocument(
        doc_id=header["id"],
        title=header["title"][:200],
        source=header["source"],
        usage_terms=header["licence"],
        digest=hashlib.sha256(raw).hexdigest(),
        text=body,
    )


def load_corpus(directory: Path) -> list[CorpusDocument]:
    """Load every ``*.md`` file in ``directory``. One refused file refuses the whole load."""
    if not directory.is_dir():
        raise CorpusError("corpus directory does not exist")
    documents = [
        parse_document(path.read_bytes(), name=path.name) for path in sorted(directory.glob("*.md"))
    ]
    seen: set[str] = set()
    for document in documents:
        if document.doc_id in seen:
            raise CorpusError("duplicate document id in corpus")
        seen.add(document.doc_id)
    return documents


def chunk_document(document: CorpusDocument) -> list[CorpusChunk]:
    """Split on blank lines and pack paragraphs up to ``MAX_CHUNK_CHARS``. IDs are ``<id>#pNN``."""
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", document.text) if p.strip()]
    packed: list[str] = []
    current = ""
    for paragraph in paragraphs:
        if current and len(current) + len(paragraph) + 2 > MAX_CHUNK_CHARS:
            packed.append(current)
            current = paragraph
        else:
            current = f"{current}\n\n{paragraph}" if current else paragraph
    if current:
        packed.append(current)
    return [CorpusChunk(f"{document.doc_id}#p{i:02d}", i, text) for i, text in enumerate(packed, 1)]
