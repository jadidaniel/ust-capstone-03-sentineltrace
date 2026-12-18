"""Persistence for list versions, entries, hits and dispositions. Every query takes a tenant ID."""

import uuid
from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.screening.models import (
    ScreeningDisposition,
    ScreeningHit,
    ScreeningListEntry,
    ScreeningListVersion,
)


class ScreeningRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def _add(self, *rows: object) -> None:
        self._session.add_all(rows)
        self._session.flush()

    # ------------------------------------------------------------------ list versions

    def find_version(
        self, tenant_id: uuid.UUID, source: str, sha256: str
    ) -> ScreeningListVersion | None:
        statement = select(ScreeningListVersion).where(
            ScreeningListVersion.tenant_id == tenant_id,
            ScreeningListVersion.source == source,
            ScreeningListVersion.sha256 == sha256,
        )
        return self._session.scalars(statement).first()

    def latest_version(self, tenant_id: uuid.UUID, source: str) -> ScreeningListVersion | None:
        statement = (
            select(ScreeningListVersion)
            .where(
                ScreeningListVersion.tenant_id == tenant_id, ScreeningListVersion.source == source
            )
            .order_by(ScreeningListVersion.version_no.desc())
        )
        return self._session.scalars(statement).first()

    def next_version_no(self, tenant_id: uuid.UUID, source: str) -> int:
        statement = select(func.max(ScreeningListVersion.version_no)).where(
            ScreeningListVersion.tenant_id == tenant_id, ScreeningListVersion.source == source
        )
        return (self._session.scalar(statement) or 0) + 1

    def get_version(
        self, tenant_id: uuid.UUID, version_id: uuid.UUID
    ) -> ScreeningListVersion | None:
        statement = select(ScreeningListVersion).where(
            ScreeningListVersion.tenant_id == tenant_id, ScreeningListVersion.id == version_id
        )
        return self._session.scalars(statement).first()

    def add_version(
        self, version: ScreeningListVersion, entries: Sequence[ScreeningListEntry]
    ) -> None:
        self._add(version)
        self._add(*entries)

    def entries_for_version(
        self, tenant_id: uuid.UUID, version_id: uuid.UUID
    ) -> Sequence[ScreeningListEntry]:
        statement = (
            select(ScreeningListEntry)
            .where(
                ScreeningListEntry.tenant_id == tenant_id,
                ScreeningListEntry.list_version_id == version_id,
            )
            .order_by(ScreeningListEntry.ordinal)
        )
        return self._session.scalars(statement).all()

    # ------------------------------------------------------------------ hits, dispositions

    def find_hit(
        self, tenant_id: uuid.UUID, version_id: uuid.UUID, entry_id: uuid.UUID, subject_ref: str
    ) -> ScreeningHit | None:
        statement = select(ScreeningHit).where(
            ScreeningHit.tenant_id == tenant_id,
            ScreeningHit.list_version_id == version_id,
            ScreeningHit.entry_id == entry_id,
            ScreeningHit.subject_ref == subject_ref,
        )
        return self._session.scalars(statement).first()

    def add_hit(self, hit: ScreeningHit) -> None:
        self._add(hit)

    def get_hit(self, tenant_id: uuid.UUID, hit_id: uuid.UUID) -> ScreeningHit | None:
        statement = select(ScreeningHit).where(
            ScreeningHit.tenant_id == tenant_id, ScreeningHit.id == hit_id
        )
        return self._session.scalars(statement).first()

    def hits_for_case(self, tenant_id: uuid.UUID, case_id: uuid.UUID) -> Sequence[ScreeningHit]:
        statement = (
            select(ScreeningHit)
            .where(ScreeningHit.tenant_id == tenant_id, ScreeningHit.case_id == case_id)
            .order_by(ScreeningHit.created_at, ScreeningHit.id)
        )
        return self._session.scalars(statement).all()

    def add_disposition(self, disposition: ScreeningDisposition) -> None:
        self._add(disposition)

    def latest_disposition(
        self, tenant_id: uuid.UUID, hit_id: uuid.UUID
    ) -> ScreeningDisposition | None:
        statement = (
            select(ScreeningDisposition)
            .where(
                ScreeningDisposition.tenant_id == tenant_id, ScreeningDisposition.hit_id == hit_id
            )
            .order_by(ScreeningDisposition.decided_at.desc(), ScreeningDisposition.id)
        )
        return self._session.scalars(statement).first()

    def dispositions_for_hit(
        self, tenant_id: uuid.UUID, hit_id: uuid.UUID
    ) -> Sequence[ScreeningDisposition]:
        statement = (
            select(ScreeningDisposition)
            .where(
                ScreeningDisposition.tenant_id == tenant_id, ScreeningDisposition.hit_id == hit_id
            )
            .order_by(ScreeningDisposition.decided_at, ScreeningDisposition.id)
        )
        return self._session.scalars(statement).all()
