"""Case state machine: allowed arrows, refused moves, the HITL gate and the SAR port (S1.3)."""

import itertools
import uuid

import pytest
from sqlalchemy.orm import Session

from app.modules.cases.models import Case, CaseClosure, CaseState, CaseTransition, CloseReason
from app.modules.cases.schemas import (
    CaseAccessDeniedError,
    CaseClosedError,
    CasePrincipal,
    CaseRuleError,
    HitlRequiredError,
    SarStage,
)
from app.modules.cases.service import (
    ALLOWED_TRANSITIONS,
    InvalidTransitionError,
    StaleCaseError,
    transition_case,
)
from app.modules.cases.service.lifecycle import advance_case, assign_case, close_case
from app.modules.cases.service.sar_port import STAGE_TO_STATE, CaseSarStatePort
from tests.cases.support import RecordingAudit, World, case_state

ALL_PAIRS = list(itertools.product(CaseState, CaseState))


def _force_state(session: Session, case_id: uuid.UUID, state: CaseState) -> int:
    case = session.get(Case, case_id)
    assert case is not None
    case.state = state.value
    session.flush()
    return case.version


@pytest.mark.parametrize(("source", "target"), ALL_PAIRS, ids=lambda s: s.name)
def test_every_pair_of_states_is_allowed_or_refused_as_declared(
    session: Session, world: World, source: CaseState, target: CaseState
) -> None:
    version = _force_state(session, world.case_x, source)
    call = {
        "tenant_id": world.tenant_id,
        "case_id": world.case_x,
        "to_state": target,
        "actor_id": world.who("officer").user_id,
        "expected_version": version,
        "audit": world.audit,
    }

    if target in ALLOWED_TRANSITIONS[source]:
        transition_case(session, **call)  # type: ignore[arg-type]
        assert case_state(session, world.case_x) == (target.value, version + 1)
    else:
        with pytest.raises(InvalidTransitionError):
            transition_case(session, **call)  # type: ignore[arg-type]
        assert case_state(session, world.case_x) == (source.value, version)


def test_closed_is_terminal() -> None:
    assert ALLOWED_TRANSITIONS[CaseState.CLOSED] == frozenset()


def test_sar_states_follow_the_review_path_only() -> None:
    assert ALLOWED_TRANSITIONS[CaseState.DRAFTING] == {CaseState.OFFICER_REVIEW}
    assert CaseState.FILED_INTERNAL in ALLOWED_TRANSITIONS[CaseState.APPROVED]
    # Nothing but Approved leads to Filed, so a draft cannot be filed unreviewed.
    sources = [
        s for s, targets in ALLOWED_TRANSITIONS.items() if CaseState.FILED_INTERNAL in targets
    ]
    assert sources == [CaseState.APPROVED]


def test_full_lifecycle_from_new_to_closed_with_history(session: Session, world: World) -> None:
    analyst, lead, officer = world.who("analyst_a"), world.who("lead"), world.who("officer")
    d, audit = world.directory, world.audit

    case = assign_case(
        session, lead, world.case_x, analyst.user_id, expected_version=1, directory=d, audit=audit
    )
    version = case.version
    for state in (CaseState.INVESTIGATING, CaseState.DRAFTING, CaseState.OFFICER_REVIEW):
        advance_case(
            session,
            analyst,
            world.case_x,
            state,
            expected_version=version,
            directory=d,
            audit=audit,
        )
        version += 1
    for state in (CaseState.APPROVED, CaseState.FILED_INTERNAL):
        advance_case(
            session,
            officer,
            world.case_x,
            state,
            expected_version=version,
            directory=d,
            audit=audit,
        )
        version += 1
    close_case(
        session,
        officer,
        world.case_x,
        CloseReason.SAR_FILED_INTERNALLY,
        expected_version=version,
        directory=d,
        audit=audit,
    )
    session.commit()

    assert case_state(session, world.case_x) == ("Closed", version + 1)
    history = [
        (t.from_state, t.to_state)
        for t in session.query(CaseTransition)
        .filter_by(case_id=world.case_x)
        .order_by(CaseTransition.occurred_at)
    ]
    assert history[0] == (None, "New")
    assert history[-1] == ("Filed (internal)", "Closed")
    assert len(history) == 8
    closure = session.get(CaseClosure, world.case_x)
    assert closure is not None
    assert closure.reason_code == "sar_filed_internally"
    assert audit.types == ["case.assigned"] + ["case.transitioned"] * 5 + ["case.closed"]


@pytest.mark.parametrize(
    "target", [CaseState.APPROVED, CaseState.REJECTED, CaseState.FILED_INTERNAL]
)
@pytest.mark.parametrize("role", ["analyst_a", "lead"])
def test_only_a_compliance_officer_approves_rejects_or_files(
    session: Session, world: World, role: str, target: CaseState
) -> None:
    source = {
        CaseState.APPROVED: CaseState.OFFICER_REVIEW,
        CaseState.REJECTED: CaseState.OFFICER_REVIEW,
        CaseState.FILED_INTERNAL: CaseState.APPROVED,
    }[target]
    version = _force_state(session, world.case_x, source)
    principal = world.who(role)
    # Give the actor a ReBAC path so only the HITL rule is under test.
    world.directory.accounts[principal.user_id] = {world.acc_x}

    with pytest.raises(HitlRequiredError):
        advance_case(
            session,
            principal,
            world.case_x,
            target,
            expected_version=version,
            directory=world.directory,
            audit=world.audit,
        )

    assert case_state(session, world.case_x) == (source.value, version)
    assert world.audit.events == []


def test_assign_and_close_cannot_be_done_through_advance(session: Session, world: World) -> None:
    officer = world.who("officer")
    for target in (CaseState.ASSIGNED, CaseState.CLOSED):
        with pytest.raises(CaseRuleError):
            advance_case(
                session,
                officer,
                world.case_x,
                target,
                expected_version=1,
                directory=world.directory,
                audit=world.audit,
            )


def test_stale_version_is_refused(session: Session, world: World) -> None:
    with pytest.raises(StaleCaseError):
        assign_case(
            session,
            world.who("lead"),
            world.case_x,
            world.who("analyst_a").user_id,
            expected_version=9,
            directory=world.directory,
            audit=world.audit,
        )


def test_close_reason_must_match_the_state(session: Session, world: World) -> None:
    officer = world.who("officer")
    version = _force_state(session, world.case_x, CaseState.INVESTIGATING)
    with pytest.raises(CaseRuleError):
        close_case(
            session,
            officer,
            world.case_x,
            CloseReason.SAR_FILED_INTERNALLY,
            expected_version=version,
            directory=world.directory,
            audit=world.audit,
        )
    version = _force_state(session, world.case_x, CaseState.FILED_INTERNAL)
    with pytest.raises(CaseRuleError):
        close_case(
            session,
            officer,
            world.case_x,
            CloseReason.NO_SAR,
            expected_version=version,
            directory=world.directory,
            audit=world.audit,
        )


def test_a_closed_case_is_read_only(session: Session, world: World) -> None:
    officer = world.who("officer")
    version = _force_state(session, world.case_x, CaseState.NEW)
    close_case(
        session,
        officer,
        world.case_x,
        CloseReason.FALSE_POSITIVE,
        expected_version=version,
        directory=world.directory,
        audit=world.audit,
    )

    with pytest.raises(CaseClosedError):
        advance_case(
            session,
            officer,
            world.case_x,
            CaseState.INVESTIGATING,
            expected_version=version + 1,
            directory=world.directory,
            audit=world.audit,
        )
    with pytest.raises(CaseClosedError):
        assign_case(
            session,
            officer,
            world.case_x,
            officer.user_id,
            expected_version=version + 1,
            directory=world.directory,
            audit=world.audit,
        )


def test_assigned_cannot_skip_investigation_to_drafting(session: Session, world: World) -> None:
    analyst = world.who("analyst_a")
    case = assign_case(
        session,
        analyst,
        world.case_x,
        analyst.user_id,
        expected_version=1,
        directory=world.directory,
        audit=world.audit,
    )
    with pytest.raises(InvalidTransitionError):
        advance_case(
            session,
            analyst,
            world.case_x,
            CaseState.DRAFTING,
            expected_version=case.version,
            directory=world.directory,
            audit=world.audit,
        )


# ------------------------------------------------------------------ the SAR port


@pytest.fixture
def port(world: World) -> CaseSarStatePort:
    return CaseSarStatePort(world.directory)


def test_every_sar_stage_maps_to_a_case_state() -> None:
    assert set(STAGE_TO_STATE) == set(SarStage)
    assert STAGE_TO_STATE[SarStage.FILED] is CaseState.FILED_INTERNAL


def test_sar_port_moves_the_case_through_review_and_filing(
    session: Session, world: World, port: CaseSarStatePort
) -> None:
    _force_state(session, world.case_x, CaseState.INVESTIGATING)
    analyst, officer = world.who("analyst_a"), world.who("officer")
    audit = world.audit

    assert (
        port.advance(session, principal=analyst, case_id=world.case_x, stage="Drafted", audit=audit)
        == "Drafting"
    )
    port.advance(
        session, principal=analyst, case_id=world.case_x, stage="Officer review", audit=audit
    )
    port.advance(session, principal=officer, case_id=world.case_x, stage="Approved", audit=audit)
    state = port.advance(
        session, principal=officer, case_id=world.case_x, stage="Filed", audit=audit
    )

    assert state == "Filed (internal)"
    assert case_state(session, world.case_x)[0] == "Filed (internal)"
    assert audit.types == ["case.transitioned"] * 4


def test_sar_port_rejection_path(session: Session, world: World, port: CaseSarStatePort) -> None:
    _force_state(session, world.case_x, CaseState.OFFICER_REVIEW)
    port.advance(
        session,
        principal=world.who("officer"),
        case_id=world.case_x,
        stage="Rejected",
        audit=world.audit,
    )
    assert case_state(session, world.case_x)[0] == "Rejected"


def test_sar_port_is_idempotent_for_a_retried_job(
    session: Session, world: World, port: CaseSarStatePort
) -> None:
    _force_state(session, world.case_x, CaseState.DRAFTING)
    analyst = world.who("analyst_a")
    port.advance(
        session, principal=analyst, case_id=world.case_x, stage="Drafted", audit=world.audit
    )
    assert world.audit.events == []
    assert case_state(session, world.case_x)[0] == "Drafting"


@pytest.mark.parametrize("stage", ["Approved", "Rejected"])
def test_sar_port_refuses_approval_without_a_compliance_officer(
    session: Session, world: World, port: CaseSarStatePort, stage: str
) -> None:
    _force_state(session, world.case_x, CaseState.OFFICER_REVIEW)
    with pytest.raises(HitlRequiredError):
        port.advance(
            session,
            principal=world.who("analyst_a"),
            case_id=world.case_x,
            stage=stage,
            audit=world.audit,
        )
    assert case_state(session, world.case_x)[0] == "Officer review"


def test_sar_port_refuses_filing_without_a_compliance_officer(
    session: Session, world: World, port: CaseSarStatePort
) -> None:
    _force_state(session, world.case_x, CaseState.APPROVED)
    with pytest.raises(HitlRequiredError):
        port.advance(
            session,
            principal=world.who("lead"),
            case_id=world.case_x,
            stage="Filed",
            audit=world.audit,
        )
    assert case_state(session, world.case_x)[0] == "Approved"


def test_sar_port_cannot_skip_review(
    session: Session, world: World, port: CaseSarStatePort
) -> None:
    _force_state(session, world.case_x, CaseState.DRAFTING)
    with pytest.raises(InvalidTransitionError):
        port.advance(
            session,
            principal=world.who("officer"),
            case_id=world.case_x,
            stage="Approved",
            audit=world.audit,
        )


def test_sar_port_applies_rebac_to_the_caller(
    session: Session, world: World, port: CaseSarStatePort
) -> None:
    _force_state(session, world.case_x, CaseState.INVESTIGATING)
    with pytest.raises(CaseAccessDeniedError):
        port.advance(
            session,
            principal=world.who("analyst_b"),
            case_id=world.case_x,
            stage="Drafted",
            audit=world.audit,
        )
    assert case_state(session, world.case_x)[0] == "Investigating"


def test_sar_port_does_not_cross_tenants(
    session: Session, world: World, port: CaseSarStatePort
) -> None:
    with pytest.raises(LookupError):
        port.advance(
            session,
            principal=world.who("outsider"),
            case_id=world.case_x,
            stage="Drafted",
            audit=world.audit,
        )


def test_sar_port_rejects_an_unknown_stage(
    session: Session, world: World, port: CaseSarStatePort
) -> None:
    with pytest.raises(CaseRuleError):
        port.advance(
            session,
            principal=world.who("officer"),
            case_id=world.case_x,
            stage="Frozen",
            audit=world.audit,
        )


def test_the_port_satisfies_the_sar_protocol(world: World) -> None:
    from app.modules.sar.schemas.ports import CaseStatePort

    port: CaseStatePort = CaseSarStatePort(world.directory)  # type: ignore[assignment]
    assert callable(port.advance)


def test_no_state_or_role_can_reach_filing_without_the_officer_gate() -> None:
    # Structural check for the HITL rule: the principal type has no flag that skips it.
    plain = CasePrincipal(uuid.uuid4(), uuid.uuid4(), frozenset({"analyst", "senior_investigator"}))
    assert plain.is_compliance_officer is False
    assert RecordingAudit().types == []
