"""SLA timers (FR-CASE-04). The clock is passed in, so tests control time.

The windows per priority are an assumption to confirm with Compliance (PRD names the timer, not
the hours). A breach is raised once per case: ``breached_at`` is set, one audit event is written
and the team lead is told through the notifier port.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.modules.audit.schemas import AuditEventType, AuditRecorder
from app.modules.cases.models import Case, CaseSla, CaseState, Priority
from app.modules.cases.repository import CaseRepository
from app.modules.cases.schemas import SlaNotifier, SlaState

SLA_WINDOWS: dict[Priority, timedelta] = {
    Priority.CRITICAL: timedelta(hours=4),
    Priority.HIGH: timedelta(hours=24),
    Priority.MEDIUM: timedelta(hours=72),
    Priority.LOW: timedelta(hours=120),
}
AT_RISK_FRACTION = 0.25  # at risk when less than a quarter of the window remains
STOPPED_STATES = frozenset({CaseState.FILED_INTERNAL.value, CaseState.CLOSED.value})


def _aware(value: datetime) -> datetime:
    """SQLite returns naive datetimes; they are UTC."""
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def start_sla(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    case_id: uuid.UUID,
    priority: Priority,
    now: datetime,
) -> CaseSla:
    sla = CaseSla(
        case_id=case_id,
        tenant_id=tenant_id,
        priority=Priority(priority).value,
        started_at=now,
        due_at=now + SLA_WINDOWS[Priority(priority)],
    )
    CaseRepository(session).add_sla(sla)
    return sla


def sla_state(sla: CaseSla | None, case: Case, now: datetime) -> SlaState:
    if sla is None or case.state in STOPPED_STATES:
        return SlaState.STOPPED
    due = _aware(sla.due_at)
    if now >= due:
        return SlaState.BREACHED
    window = due - _aware(sla.started_at)
    if due - now < window * AT_RISK_FRACTION:
        return SlaState.AT_RISK
    return SlaState.OK


def raise_breaches(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    now: datetime,
    audit: AuditRecorder,
    notifier: SlaNotifier,
) -> list[uuid.UUID]:
    """Mark every newly overdue open case as breached. Returns their case IDs.

    Safe to run repeatedly: a case already marked is skipped. Notification happens after the
    audit event is written, so an audit failure raises before anyone is told.
    """
    repo = CaseRepository(session)
    breached: list[uuid.UUID] = []
    for sla in repo.open_overdue_slas(tenant_id, now):
        case = repo.get_case(tenant_id, sla.case_id)
        if case is None:  # pragma: no cover (FK guarantees the case)
            continue
        sla.breached_at = now
        audit.record(
            tenant_id=tenant_id,
            actor_id=None,
            case_id=case.id,
            event_type=AuditEventType.CASE_SLA_BREACHED,
            payload_refs=(f"case:{case.id}",),
        )
        notifier.notify_breach(tenant_id, case.id, _aware(sla.due_at), case.assignee_id)
        breached.append(case.id)
    session.flush()
    return breached
