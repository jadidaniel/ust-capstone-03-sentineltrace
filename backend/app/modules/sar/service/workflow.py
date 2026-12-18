"""SAR workflow operations behind the API (FR-SAR-01 to FR-SAR-09, FR-CASE-07).

One ``SarService`` is built per request around the request's session. It never commits: the
API layer commits on success, rolls back on error, and commits after ``SarAccessDenied`` so
the ``access.denied`` audit event survives the refusal. Audit writes use the session's
recorder, so a failed audit write raises and nothing is committed (fail closed).

Rules enforced here:
- ``requires_compliance_hitl`` is never a parameter of any operation.
- Approval needs a listed Compliance Officer who is not the author of any version (four-eyes).
- Filing needs an approved decision on the current version, and records time, approver and
  version hash. There is no outbound client in this module.
- Edits and drafts pass the grounding gate; edits also pass the human-text guardrail.
- Erasure is refused under a legal hold or inside the retention period.
"""

from __future__ import annotations

import difflib
import json
import uuid
from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.ai_gateway.guardrails.groundedness import TXN_ID_RE
from app.modules.ai_gateway.guardrails.middleware import AI_LABEL, GuardrailViolation
from app.modules.ai_gateway.guardrails.review_text import check_review_text
from app.modules.audit.schemas import AuditEventType, AuditRecorder
from app.modules.sar.models import SarDraft, SarDraftMeta, SarJob, SarVersion
from app.modules.sar.repository import SarRepository
from app.modules.sar.schemas.errors import (
    ExportFile,
    SarAccessDeniedError,
    SarConflictError,
    SarGoneError,
    SarNotFoundError,
    SarPreconditionRequiredError,
    SarStaleError,
    SarValidationError,
    etag_for,
)
from app.modules.sar.schemas.ports import CaseAccess, GuidanceRetriever, LedgerReader, Principal
from app.modules.sar.schemas.sar_schema import parse_5ws
from app.modules.sar.schemas.views import (
    DecisionView,
    DraftGuidance,
    DraftStatus,
    DraftView,
    FilingView,
    GuidanceCitation,
    GuidancePanelView,
    GuidancePassageView,
    JobFailure,
    JobView,
    VersionView,
)
from app.modules.sar.service import content_hash, record_approval, record_filing
from app.modules.sar.service.grounding import (
    GroundingError,
    check_narrative,
    normalise_narrative,
)
from app.modules.sar.service.pdf import render_pdf
from app.modules.sar.service.worker import failure_view_detail


def _etag_matches(header: str, version_no: int) -> bool:
    candidate = header.strip()
    if candidate.startswith("W/"):
        candidate = candidate[2:]
    return candidate == etag_for(version_no)


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _diff(previous: str, current: str) -> str:
    return "\n".join(
        difflib.unified_diff(
            previous.splitlines(), current.splitlines(), "previous", "current", lineterm="", n=1
        )
    )


class SarService:
    def __init__(
        self,
        session: Session,
        *,
        audit: AuditRecorder,
        ledger: LedgerReader,
        case_access: CaseAccess,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        guidance: GuidanceRetriever | None = None,
        on_job_created: Callable[[Session, uuid.UUID, uuid.UUID], None] | None = None,
    ) -> None:
        self._guidance = guidance
        # ADR-004: lets a queue add its outbox row in the transaction that creates the job.
        self._on_job_created = on_job_created
        self._session = session
        self._repo = SarRepository(session)
        self._audit = audit
        self._ledger = ledger
        self._case_access = case_access
        self._clock = clock

    # ------------------------------------------------------------------ access helpers

    def _deny(
        self,
        principal: Principal,
        reason: str,
        *,
        case_id: uuid.UUID | None = None,
        draft_id: uuid.UUID | None = None,
    ) -> SarAccessDeniedError:
        self._audit.record(
            tenant_id=principal.tenant_id,
            actor_id=principal.user_id,
            case_id=case_id,
            event_type=AuditEventType.ACCESS_DENIED,
            payload_refs=(f"sar_draft:{draft_id}",) if draft_id else (),
        )
        return SarAccessDeniedError(reason)

    def _require_case_access(self, principal: Principal, case_id: uuid.UUID) -> None:
        if not self._case_access.can_access(principal, case_id):
            raise self._deny(principal, "case_not_assigned", case_id=case_id)

    def _load(self, principal: Principal, draft_id: uuid.UUID) -> tuple[SarDraft, SarDraftMeta]:
        draft = self._repo.get_draft(principal.tenant_id, draft_id)
        meta = self._repo.get_meta(principal.tenant_id, draft_id) if draft else None
        if draft is None or meta is None:
            raise SarNotFoundError
        self._require_case_access(principal, draft.case_id)
        if meta.erased_at is not None:
            raise SarGoneError
        return draft, meta

    def _status(self, draft: SarDraft, latest: SarVersion) -> DraftStatus:
        if self._repo.get_filing(draft.tenant_id, draft.id) is not None:
            return "filed"
        approval = self._repo.latest_approval(draft.tenant_id, draft.id, latest.id)
        if approval is None:
            return "pending_officer_approval"
        return "approved" if approval.decision == "approved" else "rejected"

    def _latest(self, draft: SarDraft) -> SarVersion:
        versions = self._repo.list_versions(draft.tenant_id, draft.id)
        if not versions:
            raise SarNotFoundError
        return versions[-1]

    # ------------------------------------------------------------------ drafting jobs

    def start_drafting(
        self, principal: Principal, case_id: uuid.UUID, idempotency_key: str | None
    ) -> tuple[JobView, bool]:
        """Create a queued job. Returns (job, created); a repeated key returns the first job."""
        if not principal.can_edit:
            raise self._deny(principal, "role_not_allowed", case_id=case_id)
        self._require_case_access(principal, case_id)
        if idempotency_key:
            existing = self._repo.job_by_key(principal.tenant_id, idempotency_key)
            if existing is not None and existing.case_id == case_id:
                return self._job_view(existing), False
        now = self._clock()
        job = SarJob(
            id=uuid.uuid4(),
            tenant_id=principal.tenant_id,
            case_id=case_id,
            requested_by_id=principal.user_id,
            status="queued",
            progress=0,
            attempts=0,
            idempotency_key=idempotency_key or None,
            created_at=now,
            updated_at=now,
        )
        self._repo.add_job(job)
        if self._on_job_created is not None:
            self._on_job_created(self._session, principal.tenant_id, job.id)
        return self._job_view(job), True

    def get_job(self, principal: Principal, job_id: uuid.UUID) -> JobView:
        job = self._repo.get_job(principal.tenant_id, job_id)
        if job is None:
            raise SarNotFoundError
        self._require_case_access(principal, job.case_id)
        return self._job_view(job)

    @staticmethod
    def _job_view(job: SarJob) -> JobView:
        failure = None
        if job.status == "failed":
            detail = failure_view_detail(job)
            failure = JobFailure(
                code=job.failure_code or "internal_error",
                message=str(detail.get("message", "Drafting failed.")),
                missing_sections=[str(s) for s in detail.get("missing_sections", [])],  # type: ignore[union-attr]
                control_id=detail.get("control_id")
                if isinstance(detail.get("control_id"), str)
                else None,  # type: ignore[arg-type]
                partial_text=detail.get("partial_text")
                if isinstance(detail.get("partial_text"), str)
                else None,  # type: ignore[arg-type]
            )
        return JobView(
            id=job.id,
            case_id=job.case_id,
            status=job.status,  # type: ignore[arg-type]
            progress=job.progress,
            attempts=job.attempts,
            draft_id=job.draft_id,
            failure=failure,
            created_at=_utc(job.created_at),
            updated_at=_utc(job.updated_at),
        )

    def list_for_case(
        self, principal: Principal, case_id: uuid.UUID
    ) -> tuple[list[DraftView], list[JobView]]:
        self._require_case_access(principal, case_id)
        drafts: list[DraftView] = []
        for draft in self._repo.drafts_for_case(principal.tenant_id, case_id):
            meta = self._repo.get_meta(principal.tenant_id, draft.id)
            if meta is not None and meta.erased_at is None:
                drafts.append(self._draft_view(draft, meta))
        jobs = [self._job_view(j) for j in self._repo.jobs_for_case(principal.tenant_id, case_id)]
        return drafts, jobs

    # ------------------------------------------------------------------ read

    def _draft_view(self, draft: SarDraft, meta: SarDraftMeta) -> DraftView:
        latest = self._latest(draft)
        status = self._status(draft, latest)
        approval = self._repo.latest_approval(draft.tenant_id, draft.id, latest.id)
        filing = self._repo.get_filing(draft.tenant_id, draft.id)
        filing_view = None
        if filing is not None:
            source = self._repo.get_approval(draft.tenant_id, filing.approval_id)
            filing_view = FilingView(
                id=filing.id,
                recorded_by_id=filing.recorded_by_id,
                approver_id=source.approver_id if source else filing.recorded_by_id,
                version_hash=filing.version_hash,
                recorded_at=_utc(filing.recorded_at),
            )
        return DraftView(
            id=draft.id,
            case_id=draft.case_id,
            status=status,
            ai_label=AI_LABEL,
            prompt_id=meta.prompt_id,
            prompt_version=meta.prompt_version,
            provider=meta.provider,
            provider_label=meta.provider_label,
            model_id=meta.model_id,
            current_version_no=latest.version_no,
            current_version_hash=latest.content_hash,
            sections=parse_5ws(latest.content),
            narrative=latest.content,
            cited_txn_ids=sorted(set(TXN_ID_RE.findall(latest.content))),
            decision=DecisionView(
                decision=approval.decision,
                approver_id=approval.approver_id,
                sar_version_id=approval.sar_version_id,
                decided_at=_utc(approval.decided_at),
            )
            if approval
            else None,
            filing=filing_view,
            legal_hold=meta.legal_hold,
            retain_until=_utc(meta.retain_until),
            created_at=_utc(draft.created_at),
            guidance=self._draft_guidance(draft),
        )

    def _draft_guidance(self, draft: SarDraft) -> DraftGuidance:
        stored = self._repo.get_guidance(draft.tenant_id, draft.id)
        if stored is None:
            return DraftGuidance()
        status, passages = stored
        return DraftGuidance(
            status=status,  # type: ignore[arg-type]
            passages=[GuidanceCitation(doc_id=d, version=v, passage_id=p) for d, v, p in passages],
        )

    def get_guidance(self, principal: Principal, case_id: uuid.UUID) -> GuidancePanelView:
        """Retrieval-only guidance for the case's findings. Makes no model call (FR-RAG-09)."""
        self._require_case_access(principal, case_id)
        if self._guidance is None:
            return GuidancePanelView(status="not_configured")
        snapshot = self._ledger.load(principal.tenant_id, case_id)
        try:
            result = self._guidance.retrieve([f.typology for f in snapshot.findings])
        except Exception:
            return GuidancePanelView(status="unavailable")
        return GuidancePanelView(
            status=result.status,
            passages=[
                GuidancePassageView(
                    doc_id=p.doc_id,
                    version=p.version,
                    passage_id=p.passage_id,
                    title=p.title,
                    source=p.source,
                    usage_terms=p.usage_terms,
                    text=p.text,
                    score=p.score,
                )
                for p in result.passages
            ],
        )

    def get_draft(self, principal: Principal, draft_id: uuid.UUID) -> DraftView:
        draft, meta = self._load(principal, draft_id)
        return self._draft_view(draft, meta)

    def list_versions(self, principal: Principal, draft_id: uuid.UUID) -> list[VersionView]:
        draft, _ = self._load(principal, draft_id)
        views: list[VersionView] = []
        previous = ""
        for version in self._repo.list_versions(draft.tenant_id, draft.id):
            views.append(
                VersionView(
                    id=version.id,
                    version_no=version.version_no,
                    author_id=version.author_id,
                    content_hash=version.content_hash,
                    narrative=version.content,
                    diff=_diff(previous, version.content) if previous else "",
                    created_at=_utc(version.created_at),
                )
            )
            previous = version.content
        return views

    # ------------------------------------------------------------------ edit (FR-SAR-04)

    def edit(
        self, principal: Principal, draft_id: uuid.UUID, narrative: str, if_match: str | None
    ) -> DraftView:
        draft, meta = self._load(principal, draft_id)
        if not principal.can_edit:
            raise self._deny(
                principal, "role_not_allowed", case_id=draft.case_id, draft_id=draft_id
            )
        if if_match is None or not if_match.strip():
            raise SarPreconditionRequiredError
        latest = self._latest(draft)
        if not _etag_matches(if_match, latest.version_no):
            raise SarStaleError
        if self._status(draft, latest) == "filed":
            raise SarConflictError("already_filed")
        try:
            check_review_text(narrative)
        except GuardrailViolation as exc:
            raise SarValidationError("narrative", f"guardrail_{exc.control_id.lower()}") from None
        try:
            check_narrative(narrative, self._ledger.load(principal.tenant_id, draft.case_id))
        except GroundingError as exc:
            raise SarValidationError("narrative", exc.code, exc.missing) from None
        content = normalise_narrative(narrative)
        if content == latest.content:
            raise SarConflictError("no_change")
        version = SarVersion(
            id=uuid.uuid4(),
            tenant_id=principal.tenant_id,
            sar_draft_id=draft.id,
            version_no=latest.version_no + 1,
            author_id=principal.user_id,
            content=content,
            content_hash=content_hash(content),
        )
        try:
            self._repo.add_version(version)
        except IntegrityError:
            raise SarStaleError from None
        self._audit.record(
            tenant_id=principal.tenant_id,
            actor_id=principal.user_id,
            case_id=draft.case_id,
            event_type=AuditEventType.SAR_VERSION_CREATED,
            payload_refs=(f"sar_version:{version.id}",),
        )
        return self._draft_view(draft, meta)

    # ------------------------------------------------------------------ approve (FR-CASE-07)

    def decide(self, principal: Principal, draft_id: uuid.UUID, decision: str) -> DraftView:
        draft, meta = self._load(principal, draft_id)
        if not principal.is_listed_officer:
            raise self._deny(
                principal, "not_listed_officer", case_id=draft.case_id, draft_id=draft_id
            )
        latest = self._latest(draft)
        if self._status(draft, latest) == "filed":
            raise SarConflictError("already_filed")
        authors = {v.author_id for v in self._repo.list_versions(draft.tenant_id, draft.id)}
        if principal.user_id == draft.author_id or principal.user_id in authors:
            raise self._deny(principal, "four_eyes", case_id=draft.case_id, draft_id=draft_id)
        if self._repo.latest_approval(draft.tenant_id, draft.id, latest.id) is not None:
            raise SarConflictError("already_decided")
        record_approval(
            self._session,
            tenant_id=principal.tenant_id,
            version=latest,
            approver_id=principal.user_id,
            decision=decision,
            audit=self._audit,
            decided_at=self._clock(),
        )
        return self._draft_view(draft, meta)

    # ------------------------------------------------------------------ filing (FR-SAR-07)

    def file_internally(self, principal: Principal, draft_id: uuid.UUID) -> DraftView:
        """Record the internal filing decision. Nothing is transmitted anywhere."""
        draft, meta = self._load(principal, draft_id)
        if not principal.is_listed_officer:
            raise self._deny(
                principal, "not_listed_officer", case_id=draft.case_id, draft_id=draft_id
            )
        latest = self._latest(draft)
        status = self._status(draft, latest)
        if status == "filed":
            raise SarConflictError("already_filed")
        approval = self._repo.latest_approval(draft.tenant_id, draft.id, latest.id)
        if status != "approved" or approval is None:
            raise self._deny(
                principal, "approval_required", case_id=draft.case_id, draft_id=draft_id
            )
        record_filing(
            self._session,
            tenant_id=principal.tenant_id,
            approval=approval,
            recorded_by_id=principal.user_id,
            audit=self._audit,
        )
        return self._draft_view(draft, meta)

    # ------------------------------------------------------------------ export (FR-SAR-06)

    def export(self, principal: Principal, draft_id: uuid.UUID, fmt: str) -> ExportFile:
        draft, meta = self._load(principal, draft_id)
        if not principal.can_edit:
            raise self._deny(
                principal, "role_not_allowed", case_id=draft.case_id, draft_id=draft_id
            )
        view = self._draft_view(draft, meta)
        if view.status not in ("approved", "filed"):
            raise SarConflictError("approval_required")
        document = export_document(view)
        stem = f"sar-{view.id}"
        if fmt == "json":
            return ExportFile(
                json.dumps(document, indent=2, sort_keys=True).encode("utf-8"),
                "application/json",
                f"{stem}.json",
            )
        return ExportFile(render_pdf(_pdf_lines(document)), "application/pdf", f"{stem}.pdf")

    # ------------------------------------------------------------------ retention (FR-SAR-09)

    def set_legal_hold(self, principal: Principal, draft_id: uuid.UUID, held: bool) -> DraftView:
        draft, meta = self._load(principal, draft_id)
        if not principal.is_listed_officer:
            raise self._deny(
                principal, "not_listed_officer", case_id=draft.case_id, draft_id=draft_id
            )
        meta.legal_hold = held
        self._session.flush()
        self._audit.record(
            tenant_id=principal.tenant_id,
            actor_id=principal.user_id,
            case_id=draft.case_id,
            event_type=AuditEventType.ADMIN_CHANGED,
            payload_refs=(f"sar_legal_hold:{draft.id}",),
        )
        return self._draft_view(draft, meta)

    def erase(self, principal: Principal, draft_id: uuid.UUID) -> None:
        """Mark a draft erased. Refused under a legal hold or inside the retention period.

        A refusal changes no data. ``sar_version`` is append-only, so a successful erase marks
        the draft erased and every read path stops serving its content; physical purge of the
        version rows is a privileged retention job, not part of this API.
        """
        draft, meta = self._load(principal, draft_id)
        if not principal.is_listed_officer:
            raise self._deny(
                principal, "not_listed_officer", case_id=draft.case_id, draft_id=draft_id
            )
        if meta.legal_hold:
            raise SarConflictError("legal_hold")
        if _utc(meta.retain_until) > self._clock():
            raise SarConflictError("retention_period")
        meta.erased_at = self._clock()
        self._session.flush()
        self._audit.record(
            tenant_id=principal.tenant_id,
            actor_id=principal.user_id,
            case_id=draft.case_id,
            event_type=AuditEventType.CASE_ERASED,
            payload_refs=(f"sar_draft:{draft.id}",),
        )


def export_document(view: DraftView) -> dict[str, object]:
    """The export contract: narrative plus the AI label and provenance (FR-SAR-06, FR-AI-05)."""
    return {
        "draft_id": str(view.id),
        "case_id": str(view.case_id),
        "ai_generated": True,
        "ai_label": view.ai_label,
        "prompt_id": view.prompt_id,
        "prompt_version": view.prompt_version,
        "provider": view.provider,
        "provider_label": view.provider_label,
        "model_id": view.model_id,
        "requires_compliance_hitl": True,
        "status": view.status,
        "version_no": view.current_version_no,
        "version_hash": view.current_version_hash,
        "narrative": view.sections,
        "cited_txn_ids": view.cited_txn_ids,
        "guidance": view.guidance.model_dump(),
        "approved_by": str(view.decision.approver_id) if view.decision else None,
        "filing_recorded_at": view.filing.recorded_at.isoformat() if view.filing else None,
        "transmitted": False,
    }


def _pdf_lines(document: dict[str, object]) -> list[str]:
    narrative = document["narrative"]
    lines = [
        "SUSPICIOUS ACTIVITY REPORT - DRAFT FOR INTERNAL REVIEW",
        str(document["ai_label"]),
        "",
        f"Prompt version: {document['prompt_version']}",
        f"Provider: {document['provider']} ({document['provider_label']})",
        f"Model ID: {document['model_id']}",
        f"Requires Compliance Officer approval (HITL): {document['requires_compliance_hitl']}",
        f"Status: {document['status']}   Version: {document['version_no']}",
        f"Version hash: {document['version_hash']}",
        "",
    ]
    if isinstance(narrative, dict):
        for name, text in narrative.items():
            lines += [f"{str(name).capitalize()}: {text}", ""]
    lines.append("Cited transactions: " + ", ".join(document["cited_txn_ids"]))  # type: ignore[arg-type]
    lines.append("This document has not been transmitted to any regulator.")
    return lines
