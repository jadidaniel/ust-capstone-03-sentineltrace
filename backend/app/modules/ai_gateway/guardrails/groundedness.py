"""Groundedness check for SAR drafts (guardrail #20, FR-05).

Every transaction ID and every money amount in a draft must appear in the ledger-derived
source text the model was given. Money tokens are: ``$1,234.50``, ``1,234.50 USD`` and any
number written with a thousands comma or a decimal part (so years and plain counts are not
mistaken for amounts).
"""

from __future__ import annotations

import re
from collections.abc import Iterable

TXN_ID_RE = re.compile(r"\bT\d{3,}\b")

_NUMBER = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+\.\d+|\d+"
_MONEY_RES = (
    re.compile(rf"\$\s?({_NUMBER})"),
    re.compile(rf"\b({_NUMBER})\s?(?:USD|dollars)\b", re.I),
    re.compile(r"(?<![\w.,/-])(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+\.\d+)(?![\w.,/-]\d)"),
)
_ANY_NUMBER_RE = re.compile(_NUMBER)


def _to_cents(token: str) -> int:
    return round(float(token.replace(",", "")) * 100)


def amounts_in(text: str) -> set[int]:
    """Money amounts in ``text``, in cents."""
    return {_to_cents(m.group(1)) for rx in _MONEY_RES for m in rx.finditer(text)}


_NOISE_RE = re.compile(
    r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?)?|\b[A-Z]{2,}-\d+\b|\bT\d{3,}\b"
)


def source_numbers(sources: Iterable[str]) -> set[int]:
    """Numbers a draft amount may legitimately equal, in cents.

    Dates and IDs are removed first (so the 11 in 2026-11-02 cannot excuse a made-up $11), and
    bare integers below 100 (counts, day numbers) are not treated as amounts.
    """
    allowed: set[int] = set()
    for text in sources:
        for m in _ANY_NUMBER_RE.finditer(_NOISE_RE.sub(" ", text)):
            token = m.group(0)
            if "." in token or "," in token or int(token) >= 100:
                allowed.add(_to_cents(token))
    return allowed


def ungrounded_txn_ids(narrative: str, known_ids: set[str]) -> list[str]:
    return sorted({t for t in TXN_ID_RE.findall(narrative) if t not in known_ids})


def ungrounded_amounts(narrative: str, sources: Iterable[str]) -> list[str]:
    allowed = source_numbers(sources)
    return sorted(f"{c / 100:,.2f}" for c in amounts_in(narrative) if c not in allowed)
