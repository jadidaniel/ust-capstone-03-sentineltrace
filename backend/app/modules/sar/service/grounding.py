"""Grounding gate for SAR narratives (FR-SAR-02), shared by drafting and officer edits.

Ported from ``_check_narrative`` in the prototype's ``app/sar_assistant.py``. Every transaction
ID, money amount and timestamp in a narrative must exist in the ledger snapshot. The checks
name the kind of problem and a count, never the offending value (NFR-07).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from app.modules.ai_gateway.guardrails.groundedness import (
    TXN_ID_RE,
    ungrounded_amounts,
)
from app.modules.sar.schemas.ports import LedgerSnapshot
from app.modules.sar.schemas.sar_schema import missing_sections, parse_5ws

# Regulatory figure a narrative may quote besides ledger amounts: the $10,000 currency
# transaction reporting threshold (data/aml_rules/sar_guidelines.md).
REFERENCE_AMOUNTS = ("$10,000.00",)

_TIMESTAMP_RE = re.compile(
    r"\b(\d{4}-\d{2}-\d{2})(?:[T ](\d{2}:\d{2})(?::(\d{2}))?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?\b"
)


class GroundingError(Exception):
    """The narrative failed the gate. ``code`` is a rule code; ``count`` is how many items."""

    def __init__(self, code: str, count: int = 0, missing: tuple[str, ...] = ()) -> None:
        super().__init__(code)
        self.code = code
        self.count = count
        self.missing = missing


@dataclass(frozen=True)
class GroundedNarrative:
    cited_txn_ids: list[str]
    sections: dict[str, str]


def _normalise(date: str, hhmm: str | None, seconds: str | None) -> str:
    if hhmm is None:
        return date
    return f"{date}T{hhmm}:{seconds or '00'}"


def _ledger_timestamps(ledger: LedgerSnapshot) -> tuple[set[str], set[str]]:
    """(full date-times, dates) that exist in the ledger, normalised."""
    raw = [t.timestamp for t in ledger.transactions]
    raw += [ts for f in ledger.findings for ts in f.timestamps]
    datetimes: set[str] = set()
    dates: set[str] = set()
    for value in raw:
        match = _TIMESTAMP_RE.search(value)
        if not match:
            continue
        dates.add(match.group(1))
        if match.group(2):
            datetimes.add(_normalise(match.group(1), match.group(2), match.group(3)))
    return datetimes, dates


def ungrounded_timestamps(text: str, ledger: LedgerSnapshot) -> list[str]:
    datetimes, dates = _ledger_timestamps(ledger)
    bad: list[str] = []
    for match in _TIMESTAMP_RE.finditer(text):
        date, hhmm, seconds = match.group(1), match.group(2), match.group(3)
        try:
            datetime.strptime(date, "%Y-%m-%d")
        except ValueError:
            bad.append("invalid")
            continue
        ok = date in dates if hhmm is None else _normalise(date, hhmm, seconds) in datetimes
        if not ok:
            bad.append("timestamp")
    return bad


def _transaction_text(ledger: LedgerSnapshot) -> str:
    return "\n".join(
        f"{t.txn_id} | {t.timestamp} | {t.txn_type} | {t.amount:.2f} | {t.channel} | "
        f"{t.counterparty} | {t.memo}"
        for t in ledger.transactions
    )


def _finding_text(ledger: LedgerSnapshot) -> str:
    return "\n".join(
        f"typology: {f.typology} | severity: {f.severity} | txn_ids: {', '.join(f.txn_ids)} "
        f"| timestamps: {', '.join(f.timestamps)} | {f.summary}"
        for f in ledger.findings
    )


def known_txn_ids(ledger: LedgerSnapshot) -> set[str]:
    return {t.txn_id for t in ledger.transactions} | {
        tid for f in ledger.findings for tid in f.txn_ids
    }


def document_texts(ledger: LedgerSnapshot) -> tuple[str, str]:
    """The (transactions, findings) text blocks given to the model and used as sources."""
    return _transaction_text(ledger), _finding_text(ledger)


def check_narrative(text: str, ledger: LedgerSnapshot) -> GroundedNarrative:
    """Raise ``GroundingError`` unless the narrative is fully grounded and has all five Ws."""
    cited = sorted(set(TXN_ID_RE.findall(text)))
    if not cited:
        raise GroundingError("no_citations")
    known = known_txn_ids(ledger)
    unknown = [c for c in cited if c not in known]
    if unknown:
        raise GroundingError("unknown_txn_id", len(unknown))
    txn_text, finding_text = document_texts(ledger)
    bad_amounts = ungrounded_amounts(text, [txn_text, finding_text, *REFERENCE_AMOUNTS])
    if bad_amounts:
        raise GroundingError("ungrounded_amount", len(bad_amounts))
    bad_times = ungrounded_timestamps(text, ledger)
    if bad_times:
        raise GroundingError("ungrounded_timestamp", len(bad_times))
    sections = parse_5ws(text)
    absent = missing_sections(sections)
    if absent:
        raise GroundingError("missing_sections", len(absent), tuple(absent))
    return GroundedNarrative(cited_txn_ids=cited, sections=sections)


def normalise_narrative(text: str) -> str:
    """Narrative as stored: the labelled 5Ws parts, one block per W, in W order."""
    sections = parse_5ws(text)
    return "\n\n".join(f"{name.capitalize()}: {sections[name]}" for name in sections)
