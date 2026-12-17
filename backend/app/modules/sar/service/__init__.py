"""SAR rules: drafts, immutable versions, four-eyes approval and internal filing.

- Every draft is created with ``requires_compliance_hitl`` true. No parameter sets it.
- A version stores the SHA-256 of its content. Versions are never edited.
- An approver must differ from the version's author (FR-CASE-07). Checked here and by
  a database constraint.
- Filing is an internal record. It needs an approved decision and never transmits.
"""

import hashlib
import uuid
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.modules.sar.models import Approval, FilingRecord, SarDraft, SarVersion
from app.modules.sar.repository import SarRepository


class FourEyesError(ValueError):
    """The approver is the author of the version. The message names the rule only."""


class ApprovalNotGrantedError(ValueError):
    """Filing needs an approved decision on the same version."""


def content_hash(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def create_draft(
    session: Session, *, tenant_id: uuid.UUID, case_id: uuid.UUID, author_id: uuid.UUID
) -> SarDraft:
    draft = SarDraft(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        case_id=case_id,
        author_id=author_id,
        requires_compliance_hitl=True,
    )
    SarRepository(session).add_draft(draft)
    return draft


def append_version(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    draft_id: uuid.UUID,
    author_id: uuid.UUID,
    content: str,
) -> SarVersion:
    repo = SarRepository(session)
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
    return version


def record_approval(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    version: SarVersion,
    approver_id: uuid.UUID,
    decision: str,
    decided_at: datetime | None = None,
) -> Approval:
    if approver_id == version.author_id:
        raise FourEyesError("the author of a SAR version cannot approve it")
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
    SarRepository(session).add_approval(approval)
    return approval


def record_filing(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    approval: Approval,
    recorded_by_id: uuid.UUID,
) -> FilingRecord:
    if approval.decision != "approved":
        raise ApprovalNotGrantedError("filing needs an approved decision")
    repo = SarRepository(session)
    version = repo.get_version(tenant_id, approval.sar_version_id)
    if version is None:
        raise ApprovalNotGrantedError("the approved version does not exist")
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
