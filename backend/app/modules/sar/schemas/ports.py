"""Interfaces the sar module needs from the rest of the system, and its data transfer types.

The sar module may not import another module's repository or models (import-linter), so the
ledger, case access, identity, queue and model gateway reach it through these protocols. The
composition root supplies the real implementations; tests supply fakes.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from sqlalchemy.orm import Session

from app.modules.ai_gateway.schemas.guidance import (
    GuidancePassage,
    GuidanceResult,
    GuidanceRetriever,
)
from app.modules.audit.schemas import AuditRecorder
from app.modules.sar.schemas.errors import ExportFile
from app.modules.sar.schemas.views import DraftView, GuidancePanelView, JobView, VersionView

__all__ = ["GuidancePassage", "GuidanceResult", "GuidanceRetriever"]

# Role values as stored by the identity module (a closed list there; plain strings here).
ROLE_ANALYST = "analyst"
ROLE_SENIOR_INVESTIGATOR = "senior_investigator"
ROLE_COMPLIANCE_OFFICER = "compliance_officer"
EDITOR_ROLES = frozenset({ROLE_ANALYST, ROLE_SENIOR_INVESTIGATOR, ROLE_COMPLIANCE_OFFICER})


@dataclass(frozen=True)
class Principal:
    """The signed-in user, as resolved by the identity layer. Roles come from the IdP mapping."""

    user_id: uuid.UUID
    tenant_id: uuid.UUID
    roles: frozenset[str]

    @property
    def is_listed_officer(self) -> bool:
        return ROLE_COMPLIANCE_OFFICER in self.roles

    @property
    def can_edit(self) -> bool:
        return bool(self.roles & EDITOR_ROLES)


# --------------------------------------------------------------------------------- ledger


@dataclass(frozen=True)
class LedgerTransaction:
    txn_id: str
    timestamp: str  # ISO 8601 date or date-time, exactly as in the ledger
    txn_type: str
    amount: Decimal
    channel: str
    counterparty: str
    memo: str


@dataclass(frozen=True)
class LedgerFinding:
    """A verified finding from detection. Timestamps align with ``txn_ids``."""

    typology: str
    severity: str
    txn_ids: tuple[str, ...]
    timestamps: tuple[str, ...]
    summary: str


@dataclass(frozen=True)
class LedgerSnapshot:
    transactions: tuple[LedgerTransaction, ...]
    findings: tuple[LedgerFinding, ...]


class LedgerReader(Protocol):
    def load(self, tenant_id: uuid.UUID, case_id: uuid.UUID) -> LedgerSnapshot:
        """Masked transactions and verified findings for the case's account."""


class CaseAccess(Protocol):
    def can_access(self, principal: Principal, case_id: uuid.UUID) -> bool:
        """True when the case exists in the tenant and the user is assigned to its account."""


# SAR progress names. The cases module maps them to case states (FR-CASE-02).
SAR_STAGE_DRAFTED = "Drafted"
SAR_STAGE_OFFICER_REVIEW = "Officer review"
SAR_STAGE_APPROVED = "Approved"
SAR_STAGE_FILED = "Filed"
SAR_STAGE_REJECTED = "Rejected"


class CaseStatePort(Protocol):
    """How sar moves a case state without importing cases internals (S1.3).

    Runs inside the caller's session and transaction, so the move and its audit event commit
    or roll back with the SAR change. Approving, rejecting and filing are refused unless the
    principal is a Compliance Officer. A move to the stage the case is already in is a no-op.
    Returns the case state label after the call.
    """

    def advance(
        self,
        session: Session,
        *,
        principal: Principal,
        case_id: uuid.UUID,
        stage: str,
        audit: AuditRecorder,
    ) -> str: ...


# --------------------------------------------------------------------------------- queue


class DraftQueue(Protocol):
    """Hands a drafting job to a worker. The job row is the durable state (ADR-004)."""

    def enqueue(self, tenant_id: uuid.UUID, job_id: uuid.UUID) -> None: ...


# --------------------------------------------------------------------------------- model


@dataclass(frozen=True)
class ModelOutput:
    text: str
    provider: str
    provider_label: str
    model_id: str
    labels: tuple[str, ...]


class GatewayBlockedError(Exception):
    """A guardrail refused the request or the reply. Carries the control ID and a reason code."""

    def __init__(self, control_id: str, reason: str) -> None:
        super().__init__(control_id)
        self.control_id = control_id
        self.reason = reason


class GatewayUnavailableError(Exception):
    """Neither provider answered."""


class ModelGateway(Protocol):
    """The sar module's only way to a model. Implemented over the ai_gateway module."""

    def complete(
        self,
        *,
        tenant_id: uuid.UUID,
        actor_id: uuid.UUID,
        case_id: uuid.UUID,
        prompt: str,
        documents: Sequence[tuple[str, str]],
        max_tokens: int,
    ) -> ModelOutput: ...


# --------------------------------------------------------------------------------- runtime


class SarOperations(Protocol):
    """What the API calls. ``service.workflow.SarService`` implements it, one per request."""

    def start_drafting(
        self, principal: Principal, case_id: uuid.UUID, idempotency_key: str | None
    ) -> tuple[JobView, bool]: ...

    def get_job(self, principal: Principal, job_id: uuid.UUID) -> JobView: ...

    def list_for_case(
        self, principal: Principal, case_id: uuid.UUID
    ) -> tuple[list[DraftView], list[JobView]]: ...

    def get_draft(self, principal: Principal, draft_id: uuid.UUID) -> DraftView: ...

    def get_guidance(self, principal: Principal, case_id: uuid.UUID) -> GuidancePanelView: ...

    def list_versions(self, principal: Principal, draft_id: uuid.UUID) -> list[VersionView]: ...

    def edit(
        self, principal: Principal, draft_id: uuid.UUID, narrative: str, if_match: str | None
    ) -> DraftView: ...

    def decide(self, principal: Principal, draft_id: uuid.UUID, decision: str) -> DraftView: ...

    def file_internally(self, principal: Principal, draft_id: uuid.UUID) -> DraftView: ...

    def export(self, principal: Principal, draft_id: uuid.UUID, fmt: str) -> ExportFile: ...

    def set_legal_hold(
        self, principal: Principal, draft_id: uuid.UUID, held: bool
    ) -> DraftView: ...

    def erase(self, principal: Principal, draft_id: uuid.UUID) -> None: ...


@dataclass
class SarRuntime:
    """What the SAR API needs, supplied by the composition root (see ``service.runtime``).

    ``authenticate`` returns None for an unauthenticated request. ``service_factory`` builds
    the per-request service around the request's session.
    """

    session_factory: Callable[[], Session]
    authenticate: Callable[[object], Principal | None]
    service_factory: Callable[[Session], SarOperations]
    queue: DraftQueue
