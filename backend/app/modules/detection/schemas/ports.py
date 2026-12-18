"""Interfaces the detection module needs from the rest of the system, and its principal.

Detection may not import another module's repository or models (import-linter), so the
transaction ledger and the account assignment reach it through these protocols. The
composition root supplies the real implementations (ingestion, identity); tests supply fakes.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from sqlalchemy.orm import Session

from app.modules.detection.schemas.views import (
    AlertDetailView,
    AlertPage,
    AlertQuery,
    RuleVersionView,
)

# Role values as stored by the identity module (a closed list there; plain strings here).
ROLE_ANALYST = "analyst"
ROLE_SENIOR_INVESTIGATOR = "senior_investigator"
ROLE_COMPLIANCE_OFFICER = "compliance_officer"
ROLE_ADMIN = "admin"

# Deny by default: a role that is not listed here reaches nothing (FR-SEC-02).
ALERT_READ_ROLES = frozenset({ROLE_ANALYST, ROLE_SENIOR_INVESTIGATOR, ROLE_COMPLIANCE_OFFICER})
ALERT_ALL_ACCOUNTS_ROLES = frozenset({ROLE_COMPLIANCE_OFFICER})
RULE_ADMIN_ROLES = frozenset({ROLE_ADMIN, ROLE_COMPLIANCE_OFFICER})


@dataclass(frozen=True)
class Principal:
    user_id: uuid.UUID
    tenant_id: uuid.UUID
    roles: frozenset[str]


@dataclass(frozen=True)
class DetectionTransaction:
    """One ledger row as detection needs it.

    ``timestamp`` is the ledger's ISO 8601 date or date-time, exactly as stored. ``memo`` is the
    raw free text: card exposure is looked for in it, and detection never copies it into a
    finding, a log line or an audit event.
    """

    txn_id: str
    account_id: uuid.UUID
    account_ref: str
    timestamp: str
    txn_type: str
    amount: Decimal
    channel: str
    memo: str


class TransactionSource(Protocol):
    """Where a detection run reads transactions from (the ingestion module, in production)."""

    def load(self, tenant_id: uuid.UUID, batch_id: str | None) -> Sequence[DetectionTransaction]:
        """Transactions of the batch, or of the whole tenant ledger when ``batch_id`` is None."""


class AccountScope(Protocol):
    """Which accounts a user may see (FR-CASE-03): assigned directly or through a team."""

    def visible_accounts(
        self, tenant_id: uuid.UUID, user_id: uuid.UUID
    ) -> frozenset[uuid.UUID]: ...


class DetectionOperations(Protocol):
    """What the API calls. ``service.alerts.AlertQueueService`` implements it, one per request."""

    def list_alerts(self, principal: Principal, query: AlertQuery) -> AlertPage: ...

    def get_alert(self, principal: Principal, alert_id: uuid.UUID) -> AlertDetailView: ...

    def list_rules(self, principal: Principal, rule_key: str | None) -> list[RuleVersionView]: ...

    def create_rule_version(
        self, principal: Principal, rule_key: str, params: dict[str, object]
    ) -> RuleVersionView: ...

    def activate_rule_version(
        self, principal: Principal, rule_id: uuid.UUID
    ) -> RuleVersionView: ...


@dataclass
class DetectionRuntime:
    """What the detection API needs, supplied by the composition root.

    ``authenticate`` returns None for an unauthenticated request. ``service_factory`` builds
    the per-request service around the request's session.
    """

    session_factory: Callable[[], Session]
    authenticate: Callable[[object], Principal | None]
    service_factory: Callable[[Session], DetectionOperations]
