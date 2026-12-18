"""Types, errors and ports of the cases module (ARCHITECTURE section 4.1).

The ports let the cases service reach identity (who sees which account), notifications and
the malware scanner without importing those modules' repositories or models. The composition
root supplies the real implementations; tests supply fakes.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol

ROLE_ANALYST = "analyst"
ROLE_SENIOR_INVESTIGATOR = "senior_investigator"
ROLE_COMPLIANCE_OFFICER = "compliance_officer"
# Roles that may act on a case they can reach. Others (auditor, admin) get no case actions.
ACTOR_ROLES = frozenset({ROLE_ANALYST, ROLE_SENIOR_INVESTIGATOR, ROLE_COMPLIANCE_OFFICER})


@dataclass(frozen=True)
class CasePrincipal:
    """The signed-in user as resolved by identity."""

    user_id: uuid.UUID
    tenant_id: uuid.UUID
    roles: frozenset[str]

    @property
    def is_compliance_officer(self) -> bool:
        return ROLE_COMPLIANCE_OFFICER in self.roles

    @property
    def can_act(self) -> bool:
        return bool(self.roles & ACTOR_ROLES)


class SlaState(StrEnum):
    OK = "ok"
    AT_RISK = "at_risk"
    BREACHED = "breached"
    STOPPED = "stopped"


class SarStage(StrEnum):
    """The SAR progress names the sar module uses, mapped to case states by the cases module."""

    DRAFTED = "Drafted"
    OFFICER_REVIEW = "Officer review"
    APPROVED = "Approved"
    FILED = "Filed"
    REJECTED = "Rejected"


# --------------------------------------------------------------------------------- errors


class CaseAccessDeniedError(PermissionError):
    """The caller has no ReBAC path to the case, or lacks the role for the action."""


class CaseClosedError(ValueError):
    """The case is closed and read-only."""


class CaseRuleError(ValueError):
    """A request broke a case rule. The message names the rule and never echoes input."""


class HitlRequiredError(PermissionError):
    """Approving, rejecting or filing needs a Compliance Officer (requires_compliance_hitl)."""


# --------------------------------------------------------------------------------- ports


class AccessDirectory(Protocol):
    """What identity tells the cases module. Both calls are tenant-scoped."""

    def visible_accounts(self, tenant_id: uuid.UUID, user_id: uuid.UUID) -> Collection[uuid.UUID]:
        """Accounts the user reaches by a direct or a team assignment."""

    def roles(self, tenant_id: uuid.UUID, user_id: uuid.UUID) -> frozenset[str]:
        """Roles of an active user in the tenant. Empty when the user is unknown there."""


class SlaNotifier(Protocol):
    """Tells the team lead about an SLA breach (FR-CASE-04). Carries IDs only."""

    def notify_breach(
        self,
        tenant_id: uuid.UUID,
        case_id: uuid.UUID,
        due_at: datetime,
        assignee_id: uuid.UUID | None,
    ) -> None: ...


class AttachmentScanner(Protocol):
    def scan(self, data: bytes, filename: str) -> str:
        """Return ``clean``, ``infected`` or ``error``. Only ``clean`` is accepted."""


@dataclass(frozen=True)
class CaseListFilter:
    state: str | None = None
    account_id: uuid.UUID | None = None
    assignee_id: uuid.UUID | None = None
    sla_state: SlaState | None = None
    sort: str = "created_at"  # created_at | due_at | state
    descending: bool = False
    limit: int = 100
    offset: int = 0


@dataclass(frozen=True)
class AttachmentUpload:
    filename: str
    content_type: str
    data: bytes
