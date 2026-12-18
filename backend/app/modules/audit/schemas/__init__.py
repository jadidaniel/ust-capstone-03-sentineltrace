"""schemas layer of the audit module (ARCHITECTURE section 4.1; FR-AUD-01).

Holds the closed list of audit event types and the recorder interface that other modules
receive as a dependency. This file imports nothing from the database layer, so a module
that imports it (sar, cases) does not pull the audit repository or models into its import
graph. The import-linter contracts in pyproject.toml depend on that.
"""

from collections.abc import Sequence
from enum import StrEnum
from typing import Protocol
from uuid import UUID


class AuditEventType(StrEnum):
    """The closed list of audit event types. An unknown value is refused by the writer."""

    SAR_DRAFT_CREATED = "sar.draft_created"
    SAR_VERSION_CREATED = "sar.version_created"
    SAR_APPROVED = "sar.approved"
    SAR_REJECTED = "sar.rejected"
    SAR_FILED = "sar.filed"
    CASE_CREATED = "case.created"
    CASE_TRANSITIONED = "case.transitioned"
    CASE_ERASED = "case.erased"
    CASE_ASSIGNED = "case.assigned"
    CASE_CLOSED = "case.closed"
    CASE_COMMENT_ADDED = "case.comment_added"
    CASE_ATTACHMENT_ADDED = "case.attachment_added"
    CASE_SLA_BREACHED = "case.sla_breached"
    SCREENING_LIST_LOADED = "screening.list_loaded"
    SCREENING_HIT_DISPOSITIONED = "screening.hit_dispositioned"
    SCREENING_TRUE_MATCH_APPROVED = "screening.true_match_approved"
    ACCESS_DENIED = "access.denied"
    SIGN_IN = "sign_in"
    SIGN_IN_FAILED = "sign_in_failed"
    SIGN_OUT = "sign_out"
    ADMIN_CHANGED = "admin.changed"
    KYC_APPLICATION_CREATED = "kyc.application_created"
    KYC_ATTESTATION_RECORDED = "kyc.attestation_recorded"
    KYC_DECISION_RECORDED = "kyc.decision_recorded"
    KYC_DECISION_APPROVED = "kyc.decision_approved"
    KYC_REVIEW_COMPLETED = "kyc.review_completed"
    KYC_LEGAL_HOLD_CHANGED = "kyc.legal_hold_changed"
    KYC_ERASED = "kyc.erased"
    INGESTION_BATCH_LOADED = "ingestion.batch_loaded"
    DETECTION_RUN_COMPLETED = "detection.run_completed"
    DETECTION_ALERT_RAISED = "detection.alert_raised"
    DETECTION_ALERT_MERGED = "detection.alert_merged"
    DETECTION_RULE_VERSION_CREATED = "detection.rule_version_created"
    DETECTION_RULE_VERSION_ACTIVATED = "detection.rule_version_activated"


class AuditRecorder(Protocol):
    """What a module needs from the audit writer. The writer is bound to the caller's session.

    The caller passes an implementation in. It must be written in the same transaction as the
    action it records; if it raises, the caller must not commit the action (FR-AUD-04).
    """

    def record(
        self,
        *,
        tenant_id: UUID,
        actor_id: UUID | None,
        case_id: UUID | None,
        event_type: AuditEventType,
        payload_refs: Sequence[str] = (),
    ) -> None: ...
