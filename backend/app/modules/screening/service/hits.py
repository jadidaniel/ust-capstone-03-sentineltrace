"""Screen counterparties against a list version and record the hits (FR-SCR-01, FR-SCR-02).

Every recorded hit carries the list version it was matched against. A hit is a lead for a
person; nothing here files a SAR, freezes an account or decides a customer.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence

from sqlalchemy.orm import Session

from app.modules.screening.models import ScreeningHit
from app.modules.screening.repository import ScreeningRepository
from app.modules.screening.schemas import Counterparty, Match, ScreeningRuleError
from app.modules.screening.service.matching import screen_counterparties


def screen_and_record(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    version_id: uuid.UUID,
    counterparties: Sequence[Counterparty],
    threshold: float | None = None,
    case_id: uuid.UUID | None = None,
    mask: Callable[[str], str] = lambda text: text,
) -> list[ScreeningHit]:
    """Screen and store hits. Re-running for the same txn, entry and version adds nothing."""
    repo = ScreeningRepository(session)
    version = repo.get_version(tenant_id, version_id)
    if version is None:
        raise ScreeningRuleError("the list version does not exist in this tenant")
    entries = repo.entries_for_version(tenant_id, version_id)
    first_entry_by_name = {}
    for entry in entries:
        first_entry_by_name.setdefault(entry.entity_name, entry)

    matches: list[Match] = screen_counterparties(
        counterparties, [e.entity_name for e in entries], threshold, mask=mask
    )
    recorded: list[ScreeningHit] = []
    for match in matches:
        entry = first_entry_by_name[match.entity_name]
        existing = repo.find_hit(tenant_id, version_id, entry.id, match.txn_id)
        if existing is not None:
            recorded.append(existing)
            continue
        hit = ScreeningHit(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            list_version_id=version_id,
            entry_id=entry.id,
            account_id=match.account_id,
            case_id=case_id,
            subject_ref=match.txn_id,
            counterparty_masked=match.counterparty[:255],
            score=match.score,
            match_type=match.match_type,
        )
        repo.add_hit(hit)
        recorded.append(hit)
    return recorded
