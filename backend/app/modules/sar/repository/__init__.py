"""Persistence for SAR drafts, versions, approvals and filing records."""

import uuid
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.sar.models import (
    Approval,
    FilingRecord,
    SarDraft,
    SarDraftGuidance,
    SarDraftGuidancePassage,
    SarDraftMeta,
    SarJob,
    SarVersion,
)


class SarRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add_guidance(
        self,
        tenant_id: uuid.UUID,
        draft_id: uuid.UUID,
        status: str,
        passages: list[tuple[str, int, str]],
    ) -> None:
        self._session.add(SarDraftGuidance(draft_id=draft_id, tenant_id=tenant_id, status=status))
        self._session.flush()
        for doc_id, version, passage_id in passages:
            self._session.add(
                SarDraftGuidancePassage(
                    draft_id=draft_id, doc_id=doc_id, version=version, passage_id=passage_id
                )
            )
        self._session.flush()

    def get_guidance(
        self, tenant_id: uuid.UUID, draft_id: uuid.UUID
    ) -> tuple[str, list[tuple[str, int, str]]] | None:
        head = self._session.scalars(
            select(SarDraftGuidance).where(
                SarDraftGuidance.tenant_id == tenant_id, SarDraftGuidance.draft_id == draft_id
            )
        ).first()
        if head is None:
            return None
        rows = self._session.scalars(
            select(SarDraftGuidancePassage)
            .where(SarDraftGuidancePassage.draft_id == draft_id)
            .order_by(SarDraftGuidancePassage.doc_id, SarDraftGuidancePassage.passage_id)
        )
        return head.status, [(r.doc_id, r.version, r.passage_id) for r in rows]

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

    # ------------------------------------------------------------------ versions and decisions

    def list_versions(self, tenant_id: uuid.UUID, draft_id: uuid.UUID) -> list[SarVersion]:
        statement = (
            select(SarVersion)
            .where(SarVersion.tenant_id == tenant_id, SarVersion.sar_draft_id == draft_id)
            .order_by(SarVersion.version_no)
        )
        return list(self._session.scalars(statement))

    def latest_approval(
        self, tenant_id: uuid.UUID, draft_id: uuid.UUID, version_id: uuid.UUID
    ) -> Approval | None:
        statement = (
            select(Approval)
            .where(
                Approval.tenant_id == tenant_id,
                Approval.sar_draft_id == draft_id,
                Approval.sar_version_id == version_id,
            )
            .order_by(Approval.decided_at.desc(), Approval.id)
        )
        return self._session.scalars(statement).first()

    def get_filing(self, tenant_id: uuid.UUID, draft_id: uuid.UUID) -> FilingRecord | None:
        statement = select(FilingRecord).where(
            FilingRecord.tenant_id == tenant_id, FilingRecord.sar_draft_id == draft_id
        )
        return self._session.scalars(statement).first()

    def get_approval(self, tenant_id: uuid.UUID, approval_id: uuid.UUID) -> Approval | None:
        statement = select(Approval).where(
            Approval.tenant_id == tenant_id, Approval.id == approval_id
        )
        return self._session.scalars(statement).first()

    def drafts_for_case(self, tenant_id: uuid.UUID, case_id: uuid.UUID) -> list[SarDraft]:
        statement = (
            select(SarDraft)
            .where(SarDraft.tenant_id == tenant_id, SarDraft.case_id == case_id)
            .order_by(SarDraft.created_at, SarDraft.id)
        )
        return list(self._session.scalars(statement))

    # ------------------------------------------------------------------ draft meta

    def add_meta(self, meta: SarDraftMeta) -> None:
        self._session.add(meta)
        self._session.flush()

    def get_meta(self, tenant_id: uuid.UUID, draft_id: uuid.UUID) -> SarDraftMeta | None:
        statement = select(SarDraftMeta).where(
            SarDraftMeta.tenant_id == tenant_id, SarDraftMeta.draft_id == draft_id
        )
        return self._session.scalars(statement).first()

    # ------------------------------------------------------------------ jobs

    def add_job(self, job: SarJob) -> None:
        self._session.add(job)
        self._session.flush()

    def get_job(self, tenant_id: uuid.UUID, job_id: uuid.UUID) -> SarJob | None:
        statement = select(SarJob).where(SarJob.tenant_id == tenant_id, SarJob.id == job_id)
        return self._session.scalars(statement).first()

    def job_by_key(self, tenant_id: uuid.UUID, key: str) -> SarJob | None:
        statement = select(SarJob).where(
            SarJob.tenant_id == tenant_id, SarJob.idempotency_key == key
        )
        return self._session.scalars(statement).first()

    def jobs_for_case(self, tenant_id: uuid.UUID, case_id: uuid.UUID) -> list[SarJob]:
        statement = (
            select(SarJob)
            .where(SarJob.tenant_id == tenant_id, SarJob.case_id == case_id)
            .order_by(SarJob.created_at.desc(), SarJob.id)
        )
        return list(self._session.scalars(statement))

    def stale_jobs(self, now: datetime, queued_before: datetime) -> list[SarJob]:
        """Running jobs whose lease expired, and jobs queued since before ``queued_before``."""
        statement = select(SarJob).where(
            ((SarJob.status == "running") & (SarJob.lease_expires_at < now))
            | ((SarJob.status == "queued") & (SarJob.updated_at < queued_before))
        )
        return list(self._session.scalars(statement))
