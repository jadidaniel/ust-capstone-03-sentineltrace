"""Comments and attachment metadata (FR-CASE-05).

Comment text passes the same guardrail check as officer edits, so card numbers, secrets and
injection text are refused before they are stored. Attachments are scanned before anything is
recorded; the bytes go to object storage under the returned key, and only metadata is kept
here. A closed case takes no new comments or attachments.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from collections.abc import Sequence

from sqlalchemy.orm import Session

from app.modules.ai_gateway.guardrails.middleware import GuardrailViolation
from app.modules.ai_gateway.guardrails.review_text import check_review_text
from app.modules.audit.schemas import AuditEventType, AuditRecorder
from app.modules.cases.models import CaseAttachment, CaseComment, ScanStatus
from app.modules.cases.repository import CaseRepository
from app.modules.cases.schemas import (
    AccessDirectory,
    AttachmentScanner,
    AttachmentUpload,
    CasePrincipal,
    CaseRuleError,
)
from app.modules.cases.service.access import load_case
from app.modules.cases.service.lifecycle import ensure_open

MAX_COMMENT_CHARS = 4000
MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024
ALLOWED_CONTENT_TYPES = frozenset(
    {"application/pdf", "image/png", "image/jpeg", "text/plain", "text/csv"}
)
_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._ -]{0,199}$")


def add_comment(
    session: Session,
    principal: CasePrincipal,
    case_id: uuid.UUID,
    body: str,
    *,
    directory: AccessDirectory,
    audit: AuditRecorder,
) -> CaseComment:
    case = load_case(session, principal, case_id, directory, act=True)
    ensure_open(case)
    text = body.strip()
    if not text:
        raise CaseRuleError("a comment cannot be empty")
    if len(text) > MAX_COMMENT_CHARS:
        raise CaseRuleError(f"a comment is limited to {MAX_COMMENT_CHARS} characters")
    try:
        check_review_text(text)
    except GuardrailViolation as violation:
        # The control ID names the rule; the text itself is never echoed.
        raise CaseRuleError(f"comment refused by guardrail {violation.control_id}") from None
    comment = CaseComment(
        id=uuid.uuid4(),
        tenant_id=principal.tenant_id,
        case_id=case_id,
        author_id=principal.user_id,
        body=text,
    )
    CaseRepository(session).add_comment(comment)
    audit.record(
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        case_id=case_id,
        event_type=AuditEventType.CASE_COMMENT_ADDED,
        payload_refs=(f"case_comment:{comment.id}",),
    )
    return comment


def add_attachment(
    session: Session,
    principal: CasePrincipal,
    case_id: uuid.UUID,
    upload: AttachmentUpload,
    *,
    directory: AccessDirectory,
    scanner: AttachmentScanner,
    audit: AuditRecorder,
) -> CaseAttachment:
    """Validate, scan and record metadata. The caller stores the bytes under ``storage_key``."""
    case = load_case(session, principal, case_id, directory, act=True)
    ensure_open(case)
    if not _FILENAME_RE.fullmatch(upload.filename) or ".." in upload.filename:
        raise CaseRuleError("the file name is not allowed")
    if upload.content_type not in ALLOWED_CONTENT_TYPES:
        raise CaseRuleError("the file type is not allowed")
    if not upload.data:
        raise CaseRuleError("the file is empty")
    if len(upload.data) > MAX_ATTACHMENT_BYTES:
        raise CaseRuleError("the file is larger than the size limit")
    if scanner.scan(upload.data, upload.filename) != ScanStatus.CLEAN.value:
        # Infected, or the scan did not finish: either way nothing is stored (fail closed).
        raise CaseRuleError("the file did not pass the malware scan")

    attachment_id = uuid.uuid4()
    attachment = CaseAttachment(
        id=attachment_id,
        tenant_id=principal.tenant_id,
        case_id=case_id,
        uploaded_by=principal.user_id,
        filename=upload.filename,
        content_type=upload.content_type,
        size_bytes=len(upload.data),
        sha256=hashlib.sha256(upload.data).hexdigest(),
        storage_key=f"{principal.tenant_id}/{case_id}/{attachment_id}",
        scan_status=ScanStatus.CLEAN.value,
    )
    CaseRepository(session).add_attachment(attachment)
    audit.record(
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        case_id=case_id,
        event_type=AuditEventType.CASE_ATTACHMENT_ADDED,
        payload_refs=(f"case_attachment:{attachment_id}",),
    )
    return attachment


def list_comments(
    session: Session, principal: CasePrincipal, case_id: uuid.UUID, *, directory: AccessDirectory
) -> Sequence[CaseComment]:
    load_case(session, principal, case_id, directory, act=False)
    return CaseRepository(session).comments_for_case(principal.tenant_id, case_id)


def list_attachments(
    session: Session, principal: CasePrincipal, case_id: uuid.UUID, *, directory: AccessDirectory
) -> Sequence[CaseAttachment]:
    load_case(session, principal, case_id, directory, act=False)
    return CaseRepository(session).attachments_for_case(principal.tenant_id, case_id)
