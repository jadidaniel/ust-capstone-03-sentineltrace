"""Case lifecycle with access checks: open, assign, advance, close (FR-CASE-02, -03, -08).

The state machine itself (``ALLOWED_TRANSITIONS``, ``transition_case``) lives in the package
``__init__``. This module adds who may move a case, and the rules around assignment and closing.
Approving, rejecting or filing needs a Compliance Officer, so ``requires_compliance_hitl`` is
never bypassed by a case move. Nothing here files a SAR with a regulator or freezes an account.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.modules.audit.schemas import AuditEventType, AuditRecorder
from app.modules.cases.models import (
    Case,
    CaseClosure,
    CaseState,
    CaseTransition,
    CloseReason,
    Priority,
)
from app.modules.cases.repository import CaseRepository
from app.modules.cases.schemas import (
    ACTOR_ROLES,
    ROLE_COMPLIANCE_OFFICER,
    ROLE_SENIOR_INVESTIGATOR,
    AccessDirectory,
    CaseAccessDeniedError,
    CaseClosedError,
    CasePrincipal,
    CaseRuleError,
    HitlRequiredError,
)
from app.modules.cases.service import (
    StaleCaseError,
    create_case,
    transition_case,
)
from app.modules.cases.service.access import load_case
from app.modules.cases.service.sla import start_sla

OFFICER_ONLY_STATES = frozenset({CaseState.APPROVED, CaseState.REJECTED, CaseState.FILED_INTERNAL})
REASSIGNABLE_STATES = frozenset(
    {CaseState.NEW, CaseState.ASSIGNED, CaseState.INVESTIGATING, CaseState.DRAFTING}
)


def ensure_open(case: Case) -> None:
    if case.state == CaseState.CLOSED.value:
        raise CaseClosedError("the case is closed and read-only")


def open_case(
    session: Session,
    *,
    principal: CasePrincipal | None,
    tenant_id: uuid.UUID,
    alert_id: uuid.UUID,
    account_id: uuid.UUID,
    priority: Priority = Priority.MEDIUM,
    now: datetime,
    audit: AuditRecorder,
) -> Case:
    """An alert opens a case in state New with its SLA timer running (FR-CASE-02, -04)."""
    case = create_case(
        session,
        tenant_id=tenant_id,
        alert_id=alert_id,
        account_id=account_id,
        actor_id=principal.user_id if principal is not None else None,
        audit=audit,
    )
    start_sla(session, tenant_id=tenant_id, case_id=case.id, priority=priority, now=now)
    return case


def advance_case(
    session: Session,
    principal: CasePrincipal,
    case_id: uuid.UUID,
    to_state: CaseState,
    *,
    expected_version: int,
    directory: AccessDirectory,
    audit: AuditRecorder,
) -> CaseTransition:
    """Move a case along an allowed arrow. Assign and close have their own functions."""
    case = load_case(session, principal, case_id, directory, act=True)
    ensure_open(case)
    target = CaseState(to_state)
    if target is CaseState.ASSIGNED:
        raise CaseRuleError("use assign_case to move a case to Assigned")
    if target is CaseState.CLOSED:
        raise CaseRuleError("use close_case to close a case with a reason code")
    if target in OFFICER_ONLY_STATES and not principal.is_compliance_officer:
        raise HitlRequiredError("a Compliance Officer must approve, reject or file")
    return transition_case(
        session,
        tenant_id=principal.tenant_id,
        case_id=case_id,
        to_state=target,
        actor_id=principal.user_id,
        expected_version=expected_version,
        audit=audit,
    )


def assign_case(
    session: Session,
    principal: CasePrincipal,
    case_id: uuid.UUID,
    assignee_id: uuid.UUID,
    *,
    expected_version: int,
    directory: AccessDirectory,
    audit: AuditRecorder,
) -> Case:
    """Set the assignee. A New case becomes Assigned.

    An analyst may only take a case for themselves. A senior investigator or a Compliance
    Officer may assign it to anyone who reaches the account.
    """
    case = load_case(session, principal, case_id, directory, act=True)
    ensure_open(case)
    if case.version != expected_version:
        raise StaleCaseError("the case changed since it was read")
    if CaseState(case.state) not in REASSIGNABLE_STATES:
        raise CaseRuleError("the case cannot be reassigned in its current state")

    lead = principal.is_compliance_officer or ROLE_SENIOR_INVESTIGATOR in principal.roles
    if assignee_id != principal.user_id and not lead:
        raise CaseAccessDeniedError("an analyst may only assign a case to themselves")

    assignee_roles = directory.roles(principal.tenant_id, assignee_id)
    if not assignee_roles & ACTOR_ROLES:
        raise CaseRuleError("the assignee is not an active case worker in this tenant")
    reaches = (
        ROLE_COMPLIANCE_OFFICER in assignee_roles
        or case.account_id in directory.visible_accounts(principal.tenant_id, assignee_id)
    )
    if not reaches:
        raise CaseRuleError("the assignee has no assignment to the case's account")

    repo = CaseRepository(session)
    now = datetime.now(UTC)
    previous = CaseState(case.state)
    case.assignee_id = assignee_id
    case.version += 1
    case.updated_at = now
    if previous is CaseState.NEW:
        case.state = CaseState.ASSIGNED.value
        repo.add_transition(
            CaseTransition(
                id=uuid.uuid4(),
                tenant_id=principal.tenant_id,
                case_id=case.id,
                from_state=previous.value,
                to_state=CaseState.ASSIGNED.value,
                actor_id=principal.user_id,
                occurred_at=now,
            )
        )
    session.flush()
    audit.record(
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        case_id=case.id,
        event_type=AuditEventType.CASE_ASSIGNED,
        payload_refs=(f"app_user:{assignee_id}",),
    )
    return case


def close_case(
    session: Session,
    principal: CasePrincipal,
    case_id: uuid.UUID,
    reason: CloseReason,
    *,
    expected_version: int,
    directory: AccessDirectory,
    audit: AuditRecorder,
) -> CaseTransition:
    """Close with a reason code. A filed case closes as ``sar_filed_internally`` only."""
    case = load_case(session, principal, case_id, directory, act=True)
    ensure_open(case)
    reason = CloseReason(reason)
    filed = case.state == CaseState.FILED_INTERNAL.value
    if filed != (reason is CloseReason.SAR_FILED_INTERNALLY):
        raise CaseRuleError("the close reason does not match the case state")
    transition = transition_case(
        session,
        tenant_id=principal.tenant_id,
        case_id=case_id,
        to_state=CaseState.CLOSED,
        actor_id=principal.user_id,
        expected_version=expected_version,
        audit=_NullAudit(),
    )
    CaseRepository(session).add_closure(
        CaseClosure(
            case_id=case_id,
            tenant_id=principal.tenant_id,
            reason_code=reason.value,
            closed_by=principal.user_id,
            closed_at=transition.occurred_at,
        )
    )
    audit.record(
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        case_id=case_id,
        event_type=AuditEventType.CASE_CLOSED,
        payload_refs=(f"case_transition:{transition.id}",),
    )
    return transition


class _NullAudit:
    """``close_case`` writes its own CASE_CLOSED event instead of CASE_TRANSITIONED."""

    def record(self, **_kwargs: object) -> None:
        return None
