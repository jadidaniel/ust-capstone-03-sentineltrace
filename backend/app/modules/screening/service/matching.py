"""Sanctions and PEP name matching, ported from ``app/aml_engine.py`` ``screen_hits`` (FR-SCR-01).

Behaviour is intact: names are stripped and casefolded; the best-scoring list entry wins and a
tie keeps the first entry; a hit needs ``score >= threshold``; the score is rounded to four
places; 1.0 is an ``exact`` match and anything lower is ``near``; blank counterparties are
skipped. The prototype read DuckDB tables; this takes plain records, so the caller decides
where they come from. ``similarity`` and ``resolve_threshold`` are the shared helpers that KYC
screening also uses, imported rather than copied so there is one definition.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from app.modules.kyc.service.screening import resolve_threshold, similarity
from app.modules.screening.schemas import Counterparty, Match


def screen_counterparties(
    counterparties: Sequence[Counterparty],
    list_names: Sequence[str],
    threshold: float | None = None,
    *,
    mask: Callable[[str], str] = lambda text: text,
) -> list[Match]:
    """Best-scoring list entry for every counterparty at or above ``threshold``."""
    limit = resolve_threshold(threshold)
    names = [(name, name.strip().casefold()) for name in list_names]

    hits: list[Match] = []
    for party in counterparties:
        key = (party.name or "").strip().casefold()
        if not key:
            continue
        best_name, best_score = "", 0.0
        for display, folded in names:
            score = similarity(key, folded)
            if score > best_score:
                best_name, best_score = display, score
        if best_name and best_score >= limit:
            hits.append(
                Match(
                    account_id=party.account_id,
                    txn_id=party.txn_id,
                    counterparty=mask(party.name),
                    entity_name=best_name,
                    score=round(best_score, 4),
                    match_type="exact" if best_score == 1.0 else "near",
                    timestamp=party.timestamp,
                )
            )
    return hits
