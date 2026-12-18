"""List versions (FR-SCR-02), hit recording (FR-SCR-01) and dispositions (FR-SCR-03)."""

from __future__ import annotations

import hashlib
import uuid
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.audit.repository import AuditEventRepository
from app.modules.screening.models import (
    HitDisposition,
    ScreeningDisposition,
    ScreeningHit,
    ScreeningListEntry,
    ScreeningListVersion,
)
from app.modules.screening.repository import ScreeningRepository
from app.modules.screening.schemas import (
    Counterparty,
    ScreeningAccessDeniedError,
    ScreeningRuleError,
)
from app.modules.screening.service.dispositions import approve_true_match, disposition_hit
from app.modules.screening.service.hits import screen_and_record
from app.modules.screening.service.lists import load_list, parse_list_csv
from tests.screening.conftest import LIST_CSV, Screen

DAY = date(2026, 12, 1)
REPO_LIST = Path(__file__).resolve().parents[3] / "data" / "sanctions_list.csv"


def _load(
    session: Session, screen: Screen, data: bytes = LIST_CSV
) -> tuple[ScreeningListVersion, bool]:
    return load_list(
        session,
        tenant_id=screen.tenant_id,
        data=data,
        list_date=DAY,
        actor_id=screen.who("senior").user_id,
        audit=screen.audit,
    )


def _events(session: Session, screen: Screen) -> list[str]:
    return [row.event_type for row in AuditEventRepository(session).list_chain(screen.tenant_id)]


# ------------------------------------------------------------------ list versions


def test_loading_a_list_creates_version_one_with_digest_and_entries(
    session: Session, screen: Screen
) -> None:
    version, created = _load(session, screen)

    assert created is True
    assert (version.source, version.version_no, version.entry_count) == ("SYNTHETIC-TEST", 1, 5)
    assert version.sha256 == hashlib.sha256(LIST_CSV).hexdigest()
    assert version.list_date == DAY
    entries = ScreeningRepository(session).entries_for_version(screen.tenant_id, version.id)
    assert [e.ordinal for e in entries] == [0, 1, 2, 3, 4]
    assert _events(session, screen) == ["screening.list_loaded"]


def test_loading_the_same_bytes_again_creates_no_new_version(
    session: Session, screen: Screen
) -> None:
    first, _ = _load(session, screen)
    again, created = _load(session, screen)

    assert created is False
    assert again.id == first.id
    assert session.query(ScreeningListVersion).count() == 1
    assert _events(session, screen) == ["screening.list_loaded"]


def test_a_changed_file_creates_the_next_version_and_keeps_the_old_one(
    session: Session, screen: Screen
) -> None:
    first, _ = _load(session, screen)
    changed = LIST_CSV + b"Corvin Hask Almeida,INDIVIDUAL,SYNTHETIC-TEST,SYN-TERR-C,ZZ,SANCTIONED\n"
    second, created = _load(session, screen, changed)

    assert created is True
    assert (second.version_no, second.entry_count) == (2, 6)
    assert second.sha256 != first.sha256
    repo = ScreeningRepository(session)
    assert len(repo.entries_for_version(screen.tenant_id, first.id)) == 5
    assert len(repo.entries_for_version(screen.tenant_id, second.id)) == 6
    latest = repo.latest_version(screen.tenant_id, "SYNTHETIC-TEST")
    assert latest is not None
    assert latest.id == second.id


def test_the_same_list_loads_independently_in_two_tenants(session: Session, screen: Screen) -> None:
    _load(session, screen)
    other, created = load_list(
        session,
        tenant_id=screen.other_tenant_id,
        data=LIST_CSV,
        list_date=DAY,
        actor_id=None,
        audit=screen.audit,
    )
    assert created is True
    assert other.version_no == 1


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"entity_name,entity_type\nA,ENTITY\n",
        LIST_CSV.replace(b"SANCTIONED", b"BANNED", 1),
        LIST_CSV.replace(b"ENTITY", b"ORGANISATION", 1),
        LIST_CSV + b"Other Source Co,ENTITY,OTHER-LIST,P,XX,SANCTIONED\n",
        b"entity_name,entity_type,list_source,program,country,status\n",
        b"\xff\xfe\x00bad",
    ],
)
def test_invalid_list_files_are_refused_and_nothing_is_stored(
    session: Session, screen: Screen, data: bytes
) -> None:
    with pytest.raises(ScreeningRuleError):
        _load(session, screen, data)
    assert session.query(ScreeningListVersion).count() == 0


def test_the_shipped_synthetic_list_parses_and_is_synthetic() -> None:
    if not REPO_LIST.is_file():
        pytest.skip("data/sanctions_list.csv is not in this checkout")
    records = parse_list_csv(REPO_LIST.read_bytes())
    assert len(records) == 30
    assert {r.list_source for r in records} == {"SYNTHETIC-TEST"}


# ------------------------------------------------------------------ hits


def _parties(screen: Screen) -> list[Counterparty]:
    return [
        Counterparty(screen.account_id, "T-1001", "Volkov Meridian Holdings", "2026-11-01"),
        Counterparty(screen.account_id, "T-1002", "Riverline Shadow Logistic", "2026-11-02"),
        Counterparty(screen.account_id, "T-1003", "Acme Bakery", "2026-11-03"),
    ]


def test_hits_are_recorded_with_the_list_version(session: Session, screen: Screen) -> None:
    version, _ = _load(session, screen)
    hits = screen_and_record(
        session, tenant_id=screen.tenant_id, version_id=version.id, counterparties=_parties(screen)
    )

    assert [(h.subject_ref, h.match_type, h.score) for h in hits] == [
        ("T-1001", "exact", 1.0),
        ("T-1002", "near", 0.9804),
    ]
    assert {h.list_version_id for h in hits} == {version.id}
    assert all(h.disposition == "open" and h.account_id == screen.account_id for h in hits)
    entry = session.get(ScreeningListEntry, hits[1].entry_id)
    assert entry is not None
    assert entry.entity_name == "Riverline Shadow Logistics"


def test_screening_again_adds_no_duplicate_hits(session: Session, screen: Screen) -> None:
    version, _ = _load(session, screen)
    kwargs = {
        "tenant_id": screen.tenant_id,
        "version_id": version.id,
        "counterparties": _parties(screen),
    }
    first = screen_and_record(session, **kwargs)  # type: ignore[arg-type]
    second = screen_and_record(session, **kwargs)  # type: ignore[arg-type]

    assert [h.id for h in first] == [h.id for h in second]
    assert session.query(ScreeningHit).count() == 2


def test_a_new_list_version_produces_its_own_hits_that_name_that_version(
    session: Session, screen: Screen
) -> None:
    v1, _ = _load(session, screen)
    v2, _ = _load(
        session, screen, LIST_CSV + b"Extra Holdings,ENTITY,SYNTHETIC-TEST,P,XX,SANCTIONED\n"
    )
    parties = _parties(screen)[:1]
    h1 = screen_and_record(
        session, tenant_id=screen.tenant_id, version_id=v1.id, counterparties=parties
    )
    h2 = screen_and_record(
        session, tenant_id=screen.tenant_id, version_id=v2.id, counterparties=parties
    )

    assert h1[0].list_version_id == v1.id
    assert h2[0].list_version_id == v2.id
    assert h1[0].id != h2[0].id


def test_a_version_from_another_tenant_is_not_usable(session: Session, screen: Screen) -> None:
    version, _ = _load(session, screen)
    with pytest.raises(ScreeningRuleError):
        screen_and_record(
            session,
            tenant_id=screen.other_tenant_id,
            version_id=version.id,
            counterparties=_parties(screen),
        )


def test_the_masked_counterparty_is_what_is_stored(session: Session, screen: Screen) -> None:
    version, _ = _load(session, screen)
    (hit, *_) = screen_and_record(
        session,
        tenant_id=screen.tenant_id,
        version_id=version.id,
        counterparties=_parties(screen),
        mask=lambda text: text[:3] + "***",
    )
    assert hit.counterparty_masked == "Vol***"


# ------------------------------------------------------------------ dispositions


@pytest.fixture
def hit(session: Session, screen: Screen) -> ScreeningHit:
    version, _ = _load(session, screen)
    (first, *_) = screen_and_record(
        session, tenant_id=screen.tenant_id, version_id=version.id, counterparties=_parties(screen)
    )
    session.commit()
    return first


def _dispose(
    session: Session,
    screen: Screen,
    hit: ScreeningHit,
    who: str,
    choice: str,
    reason: str = "Name differs by suffix",
) -> ScreeningHit:
    return disposition_hit(
        session, screen.who(who), hit.id, choice, reason, scope=screen.scope, audit=screen.audit
    )


@pytest.mark.parametrize("choice", ["false_positive", "needs_review"])
def test_an_analyst_dispositions_a_hit_with_a_reason(
    session: Session, screen: Screen, hit: ScreeningHit, choice: str
) -> None:
    result = _dispose(session, screen, hit, "analyst", choice)

    assert result.disposition == choice
    rows = ScreeningRepository(session).dispositions_for_hit(screen.tenant_id, hit.id)
    assert [(r.disposition, r.reason) for r in rows] == [(choice, "Name differs by suffix")]
    assert _events(session, screen)[-1] == "screening.hit_dispositioned"
    assert screen.audit.verify_chain(screen.tenant_id).ok is True


def test_a_reason_is_required_and_checked(
    session: Session, screen: Screen, hit: ScreeningHit
) -> None:
    for reason in ("", "   ", "x" * 1001, "mail me at a.person@example.com"):
        with pytest.raises(ScreeningRuleError):
            _dispose(session, screen, hit, "analyst", "false_positive", reason)
    assert hit.disposition == "open"


def test_an_unknown_choice_is_refused(session: Session, screen: Screen, hit: ScreeningHit) -> None:
    with pytest.raises(ScreeningRuleError):
        _dispose(session, screen, hit, "analyst", "approved")
    with pytest.raises(ScreeningRuleError):
        _dispose(session, screen, hit, "analyst", "true_match_pending")


def test_a_true_match_is_pending_until_a_second_person_approves(
    session: Session, screen: Screen, hit: ScreeningHit
) -> None:
    pending = _dispose(
        session, screen, hit, "analyst", "true_match", "Same registered name and country"
    )
    assert pending.disposition == HitDisposition.TRUE_MATCH_PENDING.value

    final = approve_true_match(
        session, screen.who("senior"), hit.id, approve=True, scope=screen.scope, audit=screen.audit
    )

    assert final.disposition == HitDisposition.TRUE_MATCH.value
    proposal = ScreeningRepository(session).latest_disposition(screen.tenant_id, hit.id)
    assert proposal is not None
    assert proposal.approver_id == screen.who("senior").user_id
    assert proposal.decided_by == screen.who("analyst").user_id
    assert _events(session, screen)[-2:] == [
        "screening.hit_dispositioned",
        "screening.true_match_approved",
    ]


def test_self_approval_is_refused(session: Session, screen: Screen, hit: ScreeningHit) -> None:
    _dispose(session, screen, hit, "senior", "true_match", "Confirmed against the list entry")

    with pytest.raises(ScreeningAccessDeniedError):
        approve_true_match(
            session,
            screen.who("senior"),
            hit.id,
            approve=True,
            scope=screen.scope,
            audit=screen.audit,
        )
    assert hit.disposition == HitDisposition.TRUE_MATCH_PENDING.value


def test_an_analyst_cannot_approve_a_true_match(
    session: Session, screen: Screen, hit: ScreeningHit
) -> None:
    _dispose(session, screen, hit, "senior", "true_match", "Confirmed against the list entry")
    with pytest.raises(ScreeningAccessDeniedError):
        approve_true_match(
            session,
            screen.who("analyst"),
            hit.id,
            approve=True,
            scope=screen.scope,
            audit=screen.audit,
        )


def test_the_database_also_refuses_a_self_approved_row(
    session: Session, screen: Screen, hit: ScreeningHit
) -> None:
    user = screen.who("senior").user_id
    from datetime import UTC, datetime

    session.add(
        ScreeningDisposition(
            id=uuid.uuid4(),
            tenant_id=screen.tenant_id,
            hit_id=hit.id,
            disposition="true_match",
            reason="x",
            decided_by=user,
            decided_at=datetime.now(UTC),
            approver_id=user,
        )
    )
    with pytest.raises(IntegrityError, match="ck_screening_disposition_four_eyes"):
        session.flush()


def test_declining_a_true_match_sends_it_back_to_review(
    session: Session, screen: Screen, hit: ScreeningHit
) -> None:
    _dispose(session, screen, hit, "analyst", "true_match", "Looks like the listed entity")
    result = approve_true_match(
        session,
        screen.who("officer"),
        hit.id,
        approve=False,
        reason="Different country on file",
        scope=screen.scope,
        audit=screen.audit,
    )
    assert result.disposition == "needs_review"
    with pytest.raises(ScreeningRuleError):
        approve_true_match(
            session,
            screen.who("officer"),
            hit.id,
            approve=False,
            reason="again",
            scope=screen.scope,
            audit=screen.audit,
        )


def test_a_decline_needs_a_reason(session: Session, screen: Screen, hit: ScreeningHit) -> None:
    _dispose(session, screen, hit, "analyst", "true_match", "Looks like the listed entity")
    with pytest.raises(ScreeningRuleError):
        approve_true_match(
            session,
            screen.who("officer"),
            hit.id,
            approve=False,
            scope=screen.scope,
            audit=screen.audit,
        )


def test_a_final_true_match_cannot_be_changed(
    session: Session, screen: Screen, hit: ScreeningHit
) -> None:
    _dispose(session, screen, hit, "analyst", "true_match", "Same registered name and country")
    approve_true_match(
        session, screen.who("senior"), hit.id, approve=True, scope=screen.scope, audit=screen.audit
    )
    with pytest.raises(ScreeningRuleError):
        _dispose(session, screen, hit, "officer", "false_positive")


def test_approval_needs_a_pending_proposal(
    session: Session, screen: Screen, hit: ScreeningHit
) -> None:
    with pytest.raises(ScreeningRuleError):
        approve_true_match(
            session,
            screen.who("senior"),
            hit.id,
            approve=True,
            scope=screen.scope,
            audit=screen.audit,
        )


# ------------------------------------------------------------------ access (negative)


def test_a_role_that_may_not_disposition_is_refused(
    session: Session, screen: Screen, hit: ScreeningHit
) -> None:
    with pytest.raises(ScreeningAccessDeniedError):
        _dispose(session, screen, hit, "auditor", "false_positive")


def test_an_analyst_without_a_path_to_the_account_is_refused(
    session: Session, screen: Screen, hit: ScreeningHit
) -> None:
    with pytest.raises(ScreeningAccessDeniedError):
        _dispose(session, screen, hit, "analyst_2", "false_positive")
    assert hit.disposition == "open"


def test_the_compliance_officer_reaches_any_account(
    session: Session, screen: Screen, hit: ScreeningHit
) -> None:
    assert _dispose(session, screen, hit, "officer", "needs_review").disposition == "needs_review"


def test_another_tenant_cannot_see_the_hit(
    session: Session, screen: Screen, hit: ScreeningHit
) -> None:
    with pytest.raises(LookupError):
        _dispose(session, screen, hit, "outsider", "false_positive")
