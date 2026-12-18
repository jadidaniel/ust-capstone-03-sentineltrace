"""Persistence for alerts, cases, state transitions and comments.

Reads take a tenant ID and, for lists, the set of account IDs the caller may see, so the
ReBAC filter (FR-CASE-03) runs in the query rather than after it.
"""

import uuid
from collections.abc import Collection, Sequence
from datetime import datetime

from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from app.modules.cases.models import (
    Alert,
    Case,
    CaseAttachment,
    CaseClosure,
    CaseComment,
    CaseSla,
    CaseTransition,
)
from app.modules.cases.schemas import CaseListFilter, SlaState

_TERMINAL_STATES = ("Filed (internal)", "Closed")


class CaseRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add_alert(self, alert: Alert) -> None:
        self._session.add(alert)
        self._session.flush()

    def add_case(self, case: Case) -> None:
        self._session.add(case)
        self._session.flush()

    def add_transition(self, transition: CaseTransition) -> None:
        self._session.add(transition)
        self._session.flush()

    def add_comment(self, comment: CaseComment) -> None:
        self._session.add(comment)
        self._session.flush()

    def get_case(self, tenant_id: uuid.UUID, case_id: uuid.UUID) -> Case | None:
        statement = select(Case).where(Case.tenant_id == tenant_id, Case.id == case_id)
        return self._session.scalars(statement).first()

    def cases_for_accounts(
        self, tenant_id: uuid.UUID, account_ids: Collection[uuid.UUID]
    ) -> Sequence[Case]:
        """Cases whose account is in ``account_ids``. An empty set returns no rows."""
        if not account_ids:
            return []
        statement = (
            select(Case)
            .where(Case.tenant_id == tenant_id, Case.account_id.in_(list(account_ids)))
            .order_by(Case.created_at, Case.id)
        )
        return self._session.scalars(statement).all()

    def transitions_for_case(
        self, tenant_id: uuid.UUID, case_id: uuid.UUID
    ) -> Sequence[CaseTransition]:
        statement = (
            select(CaseTransition)
            .where(CaseTransition.tenant_id == tenant_id, CaseTransition.case_id == case_id)
            .order_by(CaseTransition.occurred_at, CaseTransition.id)
        )
        return self._session.scalars(statement).all()

    # ------------------------------------------------------------------ queue (FR-CASE-01)

    def query_cases(
        self,
        tenant_id: uuid.UUID,
        account_ids: Collection[uuid.UUID] | None,
        criteria: CaseListFilter,
        *,
        now: datetime,
    ) -> Sequence[Case]:
        """Filtered, sorted cases. ``account_ids=None`` means the whole tenant (officer);
        an empty collection returns no rows. The ReBAC filter is part of the query."""
        if account_ids is not None and not account_ids:
            return []
        statement: Select[tuple[Case]] = (
            select(Case)
            .outerjoin(
                CaseSla, (CaseSla.case_id == Case.id) & (CaseSla.tenant_id == Case.tenant_id)
            )
            .where(Case.tenant_id == tenant_id)
        )
        if account_ids is not None:
            statement = statement.where(Case.account_id.in_(list(account_ids)))
        if criteria.state is not None:
            statement = statement.where(Case.state == criteria.state)
        if criteria.account_id is not None:
            statement = statement.where(Case.account_id == criteria.account_id)
        if criteria.assignee_id is not None:
            statement = statement.where(Case.assignee_id == criteria.assignee_id)
        if criteria.sla_state is SlaState.BREACHED:
            statement = statement.where(CaseSla.due_at < now, Case.state.not_in(_TERMINAL_STATES))
        elif criteria.sla_state is SlaState.OK:
            statement = statement.where(CaseSla.due_at >= now, Case.state.not_in(_TERMINAL_STATES))
        elif criteria.sla_state is SlaState.STOPPED:
            statement = statement.where(Case.state.in_(_TERMINAL_STATES))
        sort_columns = {
            "created_at": Case.created_at,
            "due_at": CaseSla.due_at,
            "state": Case.state,
        }
        column = sort_columns.get(criteria.sort, Case.created_at)
        statement = statement.order_by(
            column.desc() if criteria.descending else column.asc(), Case.id
        )
        statement = statement.limit(max(1, min(criteria.limit, 1000))).offset(
            max(0, criteria.offset)
        )
        return self._session.scalars(statement).all()

    # ------------------------------------------------------------------ sla, closure

    def add_sla(self, sla: CaseSla) -> None:
        self._session.add(sla)
        self._session.flush()

    def get_sla(self, tenant_id: uuid.UUID, case_id: uuid.UUID) -> CaseSla | None:
        statement = select(CaseSla).where(
            CaseSla.tenant_id == tenant_id, CaseSla.case_id == case_id
        )
        return self._session.scalars(statement).first()

    def open_overdue_slas(self, tenant_id: uuid.UUID, now: datetime) -> Sequence[CaseSla]:
        """SLAs past due, not yet marked breached, on cases that are still open."""
        statement = (
            select(CaseSla)
            .join(Case, (Case.id == CaseSla.case_id) & (Case.tenant_id == CaseSla.tenant_id))
            .where(
                CaseSla.tenant_id == tenant_id,
                CaseSla.due_at < now,
                CaseSla.breached_at.is_(None),
                Case.state.not_in(_TERMINAL_STATES),
            )
            .order_by(CaseSla.due_at, CaseSla.case_id)
        )
        return self._session.scalars(statement).all()

    def add_closure(self, closure: CaseClosure) -> None:
        self._session.add(closure)
        self._session.flush()

    def get_closure(self, tenant_id: uuid.UUID, case_id: uuid.UUID) -> CaseClosure | None:
        statement = select(CaseClosure).where(
            CaseClosure.tenant_id == tenant_id, CaseClosure.case_id == case_id
        )
        return self._session.scalars(statement).first()

    # ------------------------------------------------------------------ comments, attachments

    def comments_for_case(self, tenant_id: uuid.UUID, case_id: uuid.UUID) -> Sequence[CaseComment]:
        statement = (
            select(CaseComment)
            .where(CaseComment.tenant_id == tenant_id, CaseComment.case_id == case_id)
            .order_by(CaseComment.created_at, CaseComment.id)
        )
        return self._session.scalars(statement).all()

    def add_attachment(self, attachment: CaseAttachment) -> None:
        self._session.add(attachment)
        self._session.flush()

    def attachments_for_case(
        self, tenant_id: uuid.UUID, case_id: uuid.UUID
    ) -> Sequence[CaseAttachment]:
        statement = (
            select(CaseAttachment)
            .where(CaseAttachment.tenant_id == tenant_id, CaseAttachment.case_id == case_id)
            .order_by(CaseAttachment.created_at, CaseAttachment.id)
        )
        return self._session.scalars(statement).all()
