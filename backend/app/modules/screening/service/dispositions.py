"""Hit dispositions with a second approver for a true match (FR-SCR-03).

An analyst marks a hit false positive, true match or needs review, with a reason. A true
match is only proposed: it becomes final when a different senior investigator or Compliance
Officer approves it. The proposer cannot approve their own (also a database check). Every
step is audited with IDs only. The reason text passes the same guardrail check as comments.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.modules.ai_gateway.guardrails.middleware import GuardrailViolation
from app.modules.ai_gateway.guardrails.review_text import check_review_text
from app.modules.audit.schemas import AuditEventType, AuditRecorder
from app.modules.screening.models import (
    ANALYST_CHOICES,
    HitDisposition,
    ScreeningDisposition,
    ScreeningHit,
)
from app.modules.screening.repository import ScreeningRepository
from app.modules.screening.schemas import (
    APPROVER_ROLES,
    DISPOSITION_ROLES,
    ROLE_COMPLIANCE_OFFICER,
    AccountScope,
    ScreeningAccessDeniedError,
    ScreeningPrincipal,
    ScreeningRuleError,
)

MAX_REASON_CHARS = 1000


def _clean_reason(reason: str) -> str:
    text = reason.strip()
    if not text:
        raise ScreeningRuleError("a reason is required")
    if len(text) > MAX_REASON_CHARS:
        raise ScreeningRuleError(f"a reason is limited to {MAX_REASON_CHARS} characters")
    try:
        check_review_text(text)
    except GuardrailViolation as violation:
        raise ScreeningRuleError(f"reason refused by guardrail {violation.control_id}") from None
    return text


def _load_hit(
    session: Session,
    principal: ScreeningPrincipal,
    hit_id: uuid.UUID,
    scope: AccountScope,
    roles: frozenset[str],
) -> ScreeningHit:
    if not principal.roles & roles:
        raise ScreeningAccessDeniedError("this role may not disposition screening hits")
    hit = ScreeningRepository(session).get_hit(principal.tenant_id, hit_id)
    if hit is None:
        raise LookupError("screening hit not found in this tenant")
    if (
        hit.account_id is not None
        and ROLE_COMPLIANCE_OFFICER not in principal.roles
        and not scope.can_reach_account(
            principal.tenant_id, principal.user_id, principal.roles, hit.account_id
        )
    ):
        raise ScreeningAccessDeniedError("no assignment reaches this hit's account")
    return hit


def disposition_hit(
    session: Session,
    principal: ScreeningPrincipal,
    hit_id: uuid.UUID,
    choice: str,
    reason: str,
    *,
    scope: AccountScope,
    audit: AuditRecorder,
) -> ScreeningHit:
    hit = _load_hit(session, principal, hit_id, scope, DISPOSITION_ROLES)
    if choice not in ANALYST_CHOICES:
        raise ScreeningRuleError("the disposition is not one of the allowed choices")
    if hit.disposition in (
        HitDisposition.TRUE_MATCH.value,
        HitDisposition.TRUE_MATCH_PENDING.value,
    ):
        raise ScreeningRuleError("a true match is final or awaiting its approver")
    text = _clean_reason(reason)

    now = datetime.now(UTC)
    repo = ScreeningRepository(session)
    repo.add_disposition(
        ScreeningDisposition(
            id=uuid.uuid4(),
            tenant_id=principal.tenant_id,
            hit_id=hit.id,
            disposition=choice,
            reason=text,
            decided_by=principal.user_id,
            decided_at=now,
        )
    )
    hit.disposition = HitDisposition.TRUE_MATCH_PENDING.value if choice == "true_match" else choice
    session.flush()
    audit.record(
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        case_id=hit.case_id,
        event_type=AuditEventType.SCREENING_HIT_DISPOSITIONED,
        payload_refs=(f"screening_hit:{hit.id}",),
    )
    return hit


def approve_true_match(
    session: Session,
    principal: ScreeningPrincipal,
    hit_id: uuid.UUID,
    *,
    approve: bool,
    reason: str = "",
    scope: AccountScope,
    audit: AuditRecorder,
) -> ScreeningHit:
    """Second person confirms (or sends back) a proposed true match. Self-approval is refused."""
    hit = _load_hit(session, principal, hit_id, scope, APPROVER_ROLES)
    if hit.disposition != HitDisposition.TRUE_MATCH_PENDING.value:
        raise ScreeningRuleError("the hit has no true match waiting for approval")
    repo = ScreeningRepository(session)
    proposal = repo.latest_disposition(principal.tenant_id, hit.id)
    if proposal is None or proposal.disposition != "true_match":  # pragma: no cover
        raise ScreeningRuleError("the hit has no true match waiting for approval")
    if proposal.decided_by == principal.user_id:
        raise ScreeningAccessDeniedError("the person who proposed a true match cannot approve it")
    now = datetime.now(UTC)
    if approve:
        proposal.approver_id = principal.user_id
        proposal.approved_at = now
        hit.disposition = HitDisposition.TRUE_MATCH.value
        event = AuditEventType.SCREENING_TRUE_MATCH_APPROVED
    else:
        text = _clean_reason(reason)
        repo.add_disposition(
            ScreeningDisposition(
                id=uuid.uuid4(),
                tenant_id=principal.tenant_id,
                hit_id=hit.id,
                disposition="needs_review",
                reason=text,
                decided_by=principal.user_id,
                decided_at=now,
            )
        )
        hit.disposition = HitDisposition.NEEDS_REVIEW.value
        event = AuditEventType.SCREENING_HIT_DISPOSITIONED
    session.flush()
    audit.record(
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        case_id=hit.case_id,
        event_type=event,
        payload_refs=(f"screening_hit:{hit.id}",),
    )
    return hit
