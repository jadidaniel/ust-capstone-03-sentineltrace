"""Persistence for SAR drafts, versions, approvals and filing records."""

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.sar.models import Approval, FilingRecord, SarDraft, SarVersion


class SarRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add_draft(self, draft: SarDraft) -> None:
        self._session.add(draft)
        self._session.flush()

    def add_version(self, version: SarVersion) -> None:
        self._session.add(version)
        self._session.flush()

    def add_approval(self, approval: Approval) -> None:
        self._session.add(approval)
        self._session.flush()

    def add_filing(self, filing: FilingRecord) -> None:
        self._session.add(filing)
        self._session.flush()

    def latest_version_no(self, tenant_id: uuid.UUID, draft_id: uuid.UUID) -> int:
        statement = select(func.max(SarVersion.version_no)).where(
            SarVersion.tenant_id == tenant_id, SarVersion.sar_draft_id == draft_id
        )
        return self._session.scalar(statement) or 0

    def get_draft(self, tenant_id: uuid.UUID, draft_id: uuid.UUID) -> SarDraft | None:
        statement = select(SarDraft).where(SarDraft.tenant_id == tenant_id, SarDraft.id == draft_id)
        return self._session.scalars(statement).first()

    def get_version(self, tenant_id: uuid.UUID, version_id: uuid.UUID) -> SarVersion | None:
        statement = select(SarVersion).where(
            SarVersion.tenant_id == tenant_id, SarVersion.id == version_id
        )
        return self._session.scalars(statement).first()
