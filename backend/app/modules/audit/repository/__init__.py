"""Persistence for audit events. Append and read only; there is no update or delete."""

import uuid
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.audit.models import AuditEvent


class AuditEventRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def latest(self, tenant_id: uuid.UUID) -> AuditEvent | None:
        """The last event of a tenant chain, or None for an empty chain."""
        statement = (
            select(AuditEvent)
            .where(AuditEvent.tenant_id == tenant_id)
            .order_by(AuditEvent.sequence_no.desc())
            .limit(1)
        )
        return self._session.scalars(statement).first()

    def add(self, event: AuditEvent) -> None:
        self._session.add(event)
        self._session.flush()

    def list_chain(self, tenant_id: uuid.UUID) -> Sequence[AuditEvent]:
        statement = (
            select(AuditEvent)
            .where(AuditEvent.tenant_id == tenant_id)
            .order_by(AuditEvent.sequence_no)
        )
        return self._session.scalars(statement).all()
