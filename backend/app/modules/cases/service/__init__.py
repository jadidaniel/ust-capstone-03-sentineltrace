"""Service layer of the cases module (ARCHITECTURE section 4.1; FR-CASE-02, FR-AUD-01).

Every state change writes a ``CaseTransition`` row and one audit event through the
``AuditRecorder`` it receives. The recorder is bound to the caller's session, so an audit
failure rolls the change back with the caller's transaction (FR-AUD-04). This module imports
only the audit schemas, never the audit service or repository.
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.modules.audit.schemas import AuditEventType, AuditRecorder
from app.modules.cases.models import Case, CaseState, CaseTransition
from app.modules.cases.repository import CaseRepository

# Allowed moves between the FR-CASE-02 states. The PRD names the states but not the arrows;
# these arrows are an assumption to confirm with the workflow owner. Anything else is refused.
ALLOWED_TRANSITIONS: dict[CaseState, frozenset[CaseState]] = {
    CaseState.NEW: frozenset({CaseState.ASSIGNED, CaseState.CLOSED}),
    CaseState.ASSIGNED: frozenset({CaseState.INVESTIGATING, CaseState.CLOSED}),
    CaseState.INVESTIGATING: frozenset({CaseState.DRAFTING, CaseState.CLOSED}),
    CaseState.DRAFTING: frozenset({CaseState.OFFICER_REVIEW}),
    CaseState.OFFICER_REVIEW: frozenset(
        {CaseState.APPROVED, CaseState.REJECTED, CaseState.DRAFTING}
    ),
    CaseState.APPROVED: frozenset({CaseState.FILED_INTERNAL}),
    CaseState.FILED_INTERNAL: frozenset({CaseState.CLOSED}),
    CaseState.REJECTED: frozenset({CaseState.CLOSED}),
    CaseState.CLOSED: frozenset(),
}


class InvalidTransitionError(ValueError):
    """The requested state change is not allowed. The message names the rule only."""


class StaleCaseError(ValueError):
    """The case changed since the caller read it (optimistic version check)."""


def create_case(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    alert_id: uuid.UUID,
    account_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    audit: AuditRecorder,
) -> Case:
    repo = CaseRepository(session)
    now = datetime.now(UTC)
    case = Case(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        alert_id=alert_id,
        account_id=account_id,
        state=CaseState.NEW.value,
        version=1,
        created_at=now,
        updated_at=now,
    )
    repo.add_case(case)
    repo.add_transition(
        CaseTransition(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            case_id=case.id,
            from_state=None,
            to_state=CaseState.NEW.value,
            actor_id=actor_id,
            occurred_at=now,
        )
    )
    audit.record(
        tenant_id=tenant_id,
        actor_id=actor_id,
        case_id=case.id,
        event_type=AuditEventType.CASE_CREATED,
        payload_refs=(f"alert:{alert_id}",),
    )
    return case


def transition_case(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    case_id: uuid.UUID,
    to_state: CaseState,
    actor_id: uuid.UUID | None,
    expected_version: int,
    audit: AuditRecorder,
) -> CaseTransition:
    repo = CaseRepository(session)
    case = repo.get_case(tenant_id, case_id)
    if case is None:
        raise LookupError("case not found in this tenant")
    if case.version != expected_version:
        raise StaleCaseError("the case changed since it was read")

    from_state = CaseState(case.state)
    if CaseState(to_state) not in ALLOWED_TRANSITIONS[from_state]:
        raise InvalidTransitionError("case transition is not allowed from the current state")

    now = datetime.now(UTC)
    case.state = CaseState(to_state).value
    case.version += 1
    case.updated_at = now
    transition = CaseTransition(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        case_id=case_id,
        from_state=from_state.value,
        to_state=CaseState(to_state).value,
        actor_id=actor_id,
        occurred_at=now,
    )
    repo.add_transition(transition)
    audit.record(
        tenant_id=tenant_id,
        actor_id=actor_id,
        case_id=case_id,
        event_type=AuditEventType.CASE_TRANSITIONED,
        payload_refs=(f"case_transition:{transition.id}",),
    )
    return transition


__all__ = [
    "ALLOWED_TRANSITIONS",
    "InvalidTransitionError",
    "StaleCaseError",
    "create_case",
    "transition_case",
]
