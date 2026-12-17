"""Persistence for alerts, cases, state transitions and comments.

Reads take a tenant ID and, for lists, the set of account IDs the caller may see, so the
ReBAC filter (FR-CASE-03) runs in the query rather than after it.
"""

import uuid
from collections.abc import Collection, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.cases.models import Alert, Case, CaseComment, CaseTransition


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
