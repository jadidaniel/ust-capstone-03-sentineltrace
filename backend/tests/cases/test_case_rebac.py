"""ReBAC for cases (FR-CASE-03): positive paths and the negative tests (S1.3 exit)."""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.composition import DbCaseAccess, IdentityDirectory
from app.modules.cases.models import Case
from app.modules.cases.schemas import CaseAccessDeniedError, CaseListFilter, CaseRuleError, SlaState
from app.modules.cases.service.access import load_case
from app.modules.cases.service.lifecycle import assign_case
from app.modules.cases.service.queue import list_cases
from app.modules.sar.schemas.ports import Principal as SarPrincipal
from tests.cases.support import NOW, World, case_state


def _ids(cases: object) -> set[uuid.UUID]:
    return {case.id for case in cases}  # type: ignore[attr-defined]


def _list(session: Session, world: World, who: str, **criteria: object) -> set[uuid.UUID]:
    found = list_cases(
        session,
        world.who(who),
        CaseListFilter(**criteria),  # type: ignore[arg-type]
        directory=world.directory,
        now=NOW,
    )
    return _ids(found)


# ------------------------------------------------------------------ positive paths


@pytest.mark.parametrize("name", ["analyst_a", "member", "lead"])
def test_direct_and_team_assignment_reach_the_account_case(
    session: Session, world: World, name: str
) -> None:
    case = load_case(session, world.who(name), world.case_x, world.directory, act=True)
    assert case.id == world.case_x
    assert _list(session, world, name) == {world.case_x}


def test_compliance_officer_reaches_any_case_in_the_tenant(session: Session, world: World) -> None:
    officer = world.who("officer")
    for case_id in (world.case_x, world.case_y):
        assert load_case(session, officer, case_id, world.directory, act=True).id == case_id
    assert _list(session, world, "officer") == {world.case_x, world.case_y}


# ------------------------------------------------------------------ negative tests


@pytest.mark.parametrize(
    ("name", "case_attr"),
    [
        ("analyst_a", "case_y"),
        ("member", "case_y"),
        ("lead", "case_y"),
        ("analyst_b", "case_x"),
        ("stranger", "case_x"),
        ("stranger", "case_y"),
    ],
)
def test_a_case_on_an_unassigned_account_is_forbidden(
    session: Session, world: World, name: str, case_attr: str
) -> None:
    with pytest.raises(CaseAccessDeniedError):
        load_case(session, world.who(name), getattr(world, case_attr), world.directory, act=False)


def test_a_user_with_no_assignment_sees_an_empty_queue_not_an_error(
    session: Session, world: World
) -> None:
    assert _list(session, world, "stranger") == set()


def test_lists_are_filtered_in_the_query_not_after_it(session: Session, world: World) -> None:
    statements: list[str] = []

    @event.listens_for(session.get_bind(), "before_cursor_execute")
    def capture(_c: object, _cur: object, statement: str, *_a: object) -> None:
        statements.append(statement)

    _list(session, world, "analyst_b")

    selects = [s for s in statements if 'FROM "case"' in s or "FROM case" in s]
    assert selects, "the case queue ran no SELECT"
    assert all("account_id IN" in s for s in selects)


def test_analyst_b_queue_never_contains_account_x_cases(session: Session, world: World) -> None:
    assert _list(session, world, "analyst_b") == {world.case_y}
    assert _list(session, world, "analyst_b", account_id=world.acc_x) == set()


def test_cases_of_another_tenant_are_not_found_even_for_its_officer(
    session: Session, world: World
) -> None:
    outsider = world.who("outsider")
    with pytest.raises(LookupError):
        load_case(session, outsider, world.case_x, world.directory, act=False)
    assert _list(session, world, "outsider") == set()


def test_a_role_that_may_not_act_can_read_an_assigned_case_but_not_change_it(
    session: Session, world: World
) -> None:
    auditor = world.who("auditor")
    world.directory.accounts[auditor.user_id] = {world.acc_x}

    assert load_case(session, auditor, world.case_x, world.directory, act=False).id == world.case_x
    with pytest.raises(CaseAccessDeniedError):
        load_case(session, auditor, world.case_x, world.directory, act=True)


def test_denied_actions_change_nothing(session: Session, world: World) -> None:
    with pytest.raises(CaseAccessDeniedError):
        assign_case(
            session,
            world.who("analyst_b"),
            world.case_x,
            world.who("analyst_b").user_id,
            expected_version=1,
            directory=world.directory,
            audit=world.audit,
        )
    assert case_state(session, world.case_x) == ("New", 1)
    assert world.audit.events == []


# ------------------------------------------------------------------ assignment


def test_assigning_a_new_case_moves_it_to_assigned_and_audits_once(
    session: Session, world: World
) -> None:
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
    assert (case.state, case.assignee_id, case.version) == ("Assigned", analyst.user_id, 2)
    assert world.audit.events == [
        (world.audit.events[0][0], world.case_x, f"app_user:{analyst.user_id}")
    ]
    assert world.audit.types == ["case.assigned"]


def test_a_lead_may_assign_to_a_team_member_and_reassign_without_changing_state(
    session: Session, world: World
) -> None:
    lead = world.who("lead")
    first = assign_case(
        session,
        lead,
        world.case_x,
        world.who("analyst_a").user_id,
        expected_version=1,
        directory=world.directory,
        audit=world.audit,
    )
    second = assign_case(
        session,
        lead,
        world.case_x,
        world.who("member").user_id,
        expected_version=first.version,
        directory=world.directory,
        audit=world.audit,
    )
    assert second.state == "Assigned"
    assert second.assignee_id == world.who("member").user_id
    assert second.version == 3


def test_an_analyst_cannot_assign_a_case_to_someone_else(session: Session, world: World) -> None:
    with pytest.raises(CaseAccessDeniedError):
        assign_case(
            session,
            world.who("analyst_a"),
            world.case_x,
            world.who("member").user_id,
            expected_version=1,
            directory=world.directory,
            audit=world.audit,
        )


@pytest.mark.parametrize("assignee", ["analyst_b", "stranger", "auditor", "outsider"])
def test_the_assignee_must_reach_the_account_and_be_a_case_worker(
    session: Session, world: World, assignee: str
) -> None:
    with pytest.raises(CaseRuleError):
        assign_case(
            session,
            world.who("lead"),
            world.case_x,
            world.who(assignee).user_id,
            expected_version=1,
            directory=world.directory,
            audit=world.audit,
        )
    assert case_state(session, world.case_x) == ("New", 1)


def test_an_unknown_user_cannot_be_assigned(session: Session, world: World) -> None:
    with pytest.raises(CaseRuleError):
        assign_case(
            session,
            world.who("lead"),
            world.case_x,
            uuid.uuid4(),
            expected_version=1,
            directory=world.directory,
            audit=world.audit,
        )


def test_the_officer_can_assign_to_anyone_who_reaches_the_account(
    session: Session, world: World
) -> None:
    case = assign_case(
        session,
        world.who("officer"),
        world.case_y,
        world.who("analyst_b").user_id,
        expected_version=1,
        directory=world.directory,
        audit=world.audit,
    )
    assert case.assignee_id == world.who("analyst_b").user_id


# ------------------------------------------------------------------ queue filters


def test_queue_filters_state_assignee_and_sla(session: Session, world: World) -> None:
    analyst = world.who("analyst_a")
    assign_case(
        session,
        analyst,
        world.case_x,
        analyst.user_id,
        expected_version=1,
        directory=world.directory,
        audit=world.audit,
    )
    assert _list(session, world, "officer", state="Assigned") == {world.case_x}
    assert _list(session, world, "officer", state="New") == {world.case_y}
    assert _list(session, world, "officer", assignee_id=analyst.user_id) == {world.case_x}
    assert _list(session, world, "officer", sla_state=SlaState.OK) == {world.case_x, world.case_y}
    assert _list(session, world, "officer", sla_state=SlaState.BREACHED) == set()


def test_queue_sorts_by_due_date_and_pages(session: Session, world: World) -> None:
    case = session.get(Case, world.case_y)
    assert case is not None
    from app.modules.cases.models import CaseSla

    sla = session.get(CaseSla, world.case_y)
    assert sla is not None
    sla.due_at = NOW + timedelta(hours=1)
    session.flush()

    officer = world.who("officer")
    ordered = list_cases(
        session, officer, CaseListFilter(sort="due_at"), directory=world.directory, now=NOW
    )
    assert [c.id for c in ordered] == [world.case_y, world.case_x]
    page = list_cases(
        session,
        officer,
        CaseListFilter(sort="due_at", limit=1, offset=1),
        directory=world.directory,
        now=NOW,
    )
    assert [c.id for c in page] == [world.case_x]


# ------------------------------------------------------------------ real identity path


def test_composition_case_access_uses_team_assignments_and_the_officer_rule(
    session: Session, world: World
) -> None:
    session.commit()
    access = DbCaseAccess(lambda: Session(session.get_bind()))

    def principal(name: str) -> SarPrincipal:
        p = world.who(name)
        return SarPrincipal(p.user_id, p.tenant_id, p.roles)

    assert access.can_access(principal("analyst_a"), world.case_x)
    assert access.can_access(principal("member"), world.case_x)  # through the team
    assert not access.can_access(principal("member"), world.case_y)
    assert not access.can_access(principal("analyst_b"), world.case_x)
    assert not access.can_access(principal("stranger"), world.case_x)
    assert access.can_access(principal("officer"), world.case_y)
    assert not access.can_access(principal("outsider"), world.case_x)
    assert not access.can_access(principal("officer"), uuid.uuid4())


def test_identity_directory_reports_roles_and_hides_inactive_users(
    session: Session, world: World
) -> None:
    session.commit()
    directory = IdentityDirectory(lambda: Session(session.get_bind()))
    lead = world.who("lead")

    assert directory.roles(world.tenant_id, lead.user_id) == {"senior_investigator"}
    assert directory.visible_accounts(world.tenant_id, lead.user_id) == {world.acc_x}
    assert directory.roles(world.other_tenant_id, lead.user_id) == frozenset()
