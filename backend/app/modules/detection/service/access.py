"""Role checks and the audited refusal. Deny by default (FR-SEC-02)."""

from __future__ import annotations

import uuid
from collections.abc import Collection
from typing import NoReturn

from app.modules.audit.schemas import AuditEventType, AuditRecorder
from app.modules.detection.schemas.errors import DetectionAccessDeniedError
from app.modules.detection.schemas.ports import Principal


class AccessGuard:
    def __init__(self, audit: AuditRecorder) -> None:
        self._audit = audit

    def deny(self, principal: Principal, reason: str, payload_ref: str | None = None) -> NoReturn:
        """Record ``access.denied`` (same transaction) and refuse. The caller commits it."""
        self._audit.record(
            tenant_id=principal.tenant_id,
            actor_id=principal.user_id,
            case_id=None,
            event_type=AuditEventType.ACCESS_DENIED,
            payload_refs=(payload_ref,) if payload_ref else (),
        )
        raise DetectionAccessDeniedError(reason)

    def require_role(self, principal: Principal, allowed: Collection[str]) -> None:
        if not principal.roles & set(allowed):
            self.deny(principal, "role_not_permitted")


def alert_ref(alert_id: uuid.UUID) -> str:
    return f"alert:{alert_id}"


def rule_ref(rule_id: uuid.UUID) -> str:
    return f"rule_version:{rule_id}"
