"""Types, errors and ports of the screening module (ARCHITECTURE section 4.1)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Protocol

ROLE_SENIOR_INVESTIGATOR = "senior_investigator"
ROLE_COMPLIANCE_OFFICER = "compliance_officer"
ROLE_ANALYST = "analyst"
DISPOSITION_ROLES = frozenset({ROLE_ANALYST, ROLE_SENIOR_INVESTIGATOR, ROLE_COMPLIANCE_OFFICER})
# A true match needs a second person from these roles (FR-SCR-03).
APPROVER_ROLES = frozenset({ROLE_SENIOR_INVESTIGATOR, ROLE_COMPLIANCE_OFFICER})


@dataclass(frozen=True)
class ScreeningPrincipal:
    user_id: uuid.UUID
    tenant_id: uuid.UUID
    roles: frozenset[str]


@dataclass(frozen=True)
class Counterparty:
    """One ledger counterparty to screen. ``txn_id`` is the cite for any hit."""

    account_id: uuid.UUID | None
    txn_id: str
    name: str
    timestamp: str = ""


@dataclass(frozen=True)
class ListRecord:
    entity_name: str
    entity_type: str
    list_source: str
    program: str
    country: str
    status: str


@dataclass(frozen=True)
class Match:
    """A screening result, as ``aml_engine.ScreeningHit`` but keyed to a list entry."""

    account_id: uuid.UUID | None
    txn_id: str
    counterparty: str  # masked
    entity_name: str
    score: float  # 1.0 = exact (case-insensitive), otherwise the sequence ratio
    match_type: str  # exact | near
    timestamp: str = ""


class ScreeningRuleError(ValueError):
    """A request broke a screening rule. The message names the rule and never echoes input."""


class ScreeningAccessDeniedError(PermissionError):
    """The caller's role may not do this."""


class AccountScope(Protocol):
    """Lets a hit be dispositioned only by someone who reaches the hit's account."""

    def can_reach_account(
        self, tenant_id: uuid.UUID, user_id: uuid.UUID, roles: frozenset[str], account_id: uuid.UUID
    ) -> bool: ...
