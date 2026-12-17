"""SAR rules: drafts, immutable versions, four-eyes approval and internal filing.

- Every draft is created with ``requires_compliance_hitl`` true. No parameter sets it.
- A version stores the SHA-256 of its content. Versions are never edited.
- An approver must differ from the version's author (FR-CASE-07). Checked here and by
  a database constraint.
- Filing is an internal record. It needs an approved decision and never transmits.
- Every action writes one audit event through the ``AuditRecorder`` it receives. The
  recorder is bound to the caller's session, so a failed audit write raises here and the
  caller must not commit (FR-AUD-04). This module imports only the audit schemas, never the
  audit service or repository (import-linter contracts in pyproject.toml).
"""

import hashlib
import uuid
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.modules.audit.schemas import AuditEventType, AuditRecorder
from app.modules.sar.models import Approval, FilingRecord, SarDraft, SarVersion
from app.modules.sar.repository import SarRepository

_APPROVAL_EVENTS: dict[str, AuditEventType] = {
    "approved": AuditEventType.SAR_APPROVED,
    "rejected": AuditEventType.SAR_REJECTED,
}


def _draft_for(repo: SarRepository, tenant_id: uuid.UUID, draft_id: uuid.UUID) -> SarDraft:
    draft = repo.get_draft(tenant_id, draft_id)
    if draft is None:
        raise LookupError("SAR draft not found in this tenant")
    return draft


class FourEyesError(ValueError):
    """The approver is the author of the version. The message names the rule only."""


class ApprovalNotGrantedError(ValueError):
    """Filing needs an approved decision on the same version."""


def content_hash(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def create_draft(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    case_id: uuid.UUID,
    author_id: uuid.UUID,
    audit: AuditRecorder,
) -> SarDraft:
    draft = SarDraft(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        case_id=case_id,
        author_id=author_id,
        requires_compliance_hitl=True,
    )
    SarRepository(session).add_draft(draft)
    audit.record(
        tenant_id=tenant_id,
        actor_id=author_id,
        case_id=case_id,
        event_type=AuditEventType.SAR_DRAFT_CREATED,
        payload_refs=(f"sar_draft:{draft.id}",),
    )
    return draft


def append_version(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    draft_id: uuid.UUID,
    author_id: uuid.UUID,
    content: str,
    audit: AuditRecorder,
) -> SarVersion:
    repo = SarRepository(session)
    draft = _draft_for(repo, tenant_id, draft_id)
    version = SarVersion(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        sar_draft_id=draft_id,
        version_no=repo.latest_version_no(tenant_id, draft_id) + 1,
        author_id=author_id,
        content=content,
        content_hash=content_hash(content),
    )
    repo.add_version(version)
    audit.record(
        tenant_id=tenant_id,
        actor_id=author_id,
        case_id=draft.case_id,
        event_type=AuditEventType.SAR_VERSION_CREATED,
        payload_refs=(f"sar_version:{version.id}",),
    )
    return version


def record_approval(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    version: SarVersion,
    approver_id: uuid.UUID,
    decision: str,
    audit: AuditRecorder,
    decided_at: datetime | None = None,
) -> Approval:
    if approver_id == version.author_id:
        raise FourEyesError("the author of a SAR version cannot approve it")
    event_type = _APPROVAL_EVENTS.get(decision)
    if event_type is None:
        raise ValueError("decision must be 'approved' or 'rejected'")
    repo = SarRepository(session)
    draft = _draft_for(repo, tenant_id, version.sar_draft_id)
    approval = Approval(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        sar_draft_id=version.sar_draft_id,
        sar_version_id=version.id,
        author_id=version.author_id,
        approver_id=approver_id,
        decision=decision,
        decided_at=datetime.now(UTC) if decided_at is None else decided_at,
    )
    repo.add_approval(approval)
    audit.record(
        tenant_id=tenant_id,
        actor_id=approver_id,
        case_id=draft.case_id,
        event_type=event_type,
        payload_refs=(f"sar_approval:{approval.id}",),
    )
    return approval


def record_filing(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    approval: Approval,
    recorded_by_id: uuid.UUID,
    audit: AuditRecorder,
) -> FilingRecord:
    if approval.decision != "approved":
        raise ApprovalNotGrantedError("filing needs an approved decision")
    repo = SarRepository(session)
    version = repo.get_version(tenant_id, approval.sar_version_id)
    if version is None:
        raise ApprovalNotGrantedError("the approved version does not exist")
    draft = _draft_for(repo, tenant_id, approval.sar_draft_id)
    filing = FilingRecord(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        sar_draft_id=approval.sar_draft_id,
        sar_version_id=approval.sar_version_id,
        approval_id=approval.id,
        recorded_by_id=recorded_by_id,
        version_hash=version.content_hash,
        recorded_at=datetime.now(UTC),
    )
    repo.add_filing(filing)
    audit.record(
        tenant_id=tenant_id,
        actor_id=recorded_by_id,
        case_id=draft.case_id,
        event_type=AuditEventType.SAR_FILED,
        payload_refs=(f"filing_record:{filing.id}",),
    )
    return filing


__all__ = [
    "ApprovalNotGrantedError",
    "FourEyesError",
    "append_version",
    "content_hash",
    "create_draft",
    "record_approval",
    "record_filing",
]
