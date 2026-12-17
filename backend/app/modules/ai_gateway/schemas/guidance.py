"""Types for guidance retrieval (FR-RAG, ADR-007).

The query vocabulary is closed on purpose (FR-RAG-06): a retrieval query is one fixed phrase per
typology and finding type. Nothing from a case (account token, name, amount, free text) can
enter it, because the only inputs are keys of the two maps below and anything else is dropped.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Literal, Protocol

EMBEDDING_DIM: Final[int] = 384

# Closed vocabulary: canonical typology -> fixed query phrase.
TYPOLOGY_PHRASES: Final[dict[str, str]] = {
    "structuring": "structuring cash deposits just below the reporting threshold",
    "smurfing": "smurfing many small deposits by several people into one account",
    "mule_account": "money mule account receiving and forwarding funds for others",
    "rapid_movement": "rapid movement of funds in and out, round-tripping, pass-through",
    "card_exposure": "payment card data exposure and card fraud indicators",
}

# Names the detection rules use today, mapped onto the canonical keys above.
TYPOLOGY_ALIASES: Final[dict[str, str]] = {
    "velocity": "rapid_movement",
    "round_tripping": "rapid_movement",
    "card_data_exposure": "card_exposure",
}

FINDING_TYPE_PHRASES: Final[dict[str, str]] = {
    "definition": "definition and red flags",
    "narrative": "what to state in a suspicious activity narrative",
}
DEFAULT_FINDING_TYPE: Final[str] = "narrative"

RetrievalStatus = Literal["used", "below_floor", "no_query"]


def canonical_typology(value: str) -> str | None:
    """Canonical typology key, or None when ``value`` is not in the closed vocabulary."""
    key = value.strip().lower().replace("-", "_").replace(" ", "_")
    key = TYPOLOGY_ALIASES.get(key, key)
    return key if key in TYPOLOGY_PHRASES else None


def build_query_text(typology: str, finding_type: str = DEFAULT_FINDING_TYPE) -> str | None:
    """The retrieval query for one typology and finding type, or None when either is unknown."""
    canonical = canonical_typology(typology)
    phrase = FINDING_TYPE_PHRASES.get(finding_type)
    if canonical is None or phrase is None:
        return None
    return f"{TYPOLOGY_PHRASES[canonical]}; {phrase}"


class Embedder(Protocol):
    """Turns text into vectors of ``EMBEDDING_DIM`` floats. Local only: no call leaves the host."""

    name: str
    dim: int

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


@dataclass(frozen=True)
class GuidancePassage:
    """One retrieved passage with its citation: doc ID, version, passage ID, source, licence."""

    doc_id: str
    version: int
    passage_id: str
    title: str
    source: str
    usage_terms: str
    text: str
    score: float


@dataclass(frozen=True)
class GuidanceResult:
    status: RetrievalStatus
    passages: tuple[GuidancePassage, ...] = ()


class GuidanceRetriever(Protocol):
    """Retrieval by typology only. Makes no model call."""

    def retrieve(
        self, typologies: Sequence[str], finding_type: str = DEFAULT_FINDING_TYPE
    ) -> GuidanceResult: ...
