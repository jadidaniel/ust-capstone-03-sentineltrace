"""The per-request detection service: alert queue plus rule versions, behind one interface."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.modules.audit.schemas import AuditRecorder
from app.modules.detection.repository import AlertRepository, RuleVersionRepository
from app.modules.detection.schemas.ports import (
    AccountScope,
    DetectionOperations,
    DetectionRuntime,
    Principal,
)
from app.modules.detection.schemas.views import (
    AlertDetailView,
    AlertPage,
    AlertQuery,
    RuleVersionView,
)
from app.modules.detection.service.access import AccessGuard
from app.modules.detection.service.queue import AlertQueueService
from app.modules.detection.service.rules import RuleService
from app.modules.detection.service.runner import DetectionRunner


class DetectionService:
    """Implements ``DetectionOperations``. Build one per request around the request's session."""

    def __init__(
        self,
        session: Session,
        *,
        audit: AuditRecorder,
        scope: AccountScope,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        guard = AccessGuard(audit)
        alerts = AlertRepository(session)
        self.rules = RuleService(RuleVersionRepository(session), audit, guard, clock)
        self.queue = AlertQueueService(alerts, scope, guard)
        self.runner = DetectionRunner(alerts, self.rules, audit, clock)

    def list_alerts(self, principal: Principal, query: AlertQuery) -> AlertPage:
        return self.queue.list_alerts(principal, query)

    def get_alert(self, principal: Principal, alert_id: uuid.UUID) -> AlertDetailView:
        return self.queue.get_alert(principal, alert_id)

    def list_rules(self, principal: Principal, rule_key: str | None) -> list[RuleVersionView]:
        return self.rules.list_versions(principal, rule_key)

    def create_rule_version(
        self, principal: Principal, rule_key: str, params: dict[str, Any]
    ) -> RuleVersionView:
        return self.rules.create_version(principal, rule_key, params)

    def activate_rule_version(self, principal: Principal, rule_id: uuid.UUID) -> RuleVersionView:
        return self.rules.activate(principal, rule_id)


def build_runtime(
    *,
    session_factory: Callable[[], Session],
    audit_factory: Callable[[Session], AuditRecorder],
    authenticate: Callable[[object], Principal | None],
    scope: AccountScope,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> DetectionRuntime:
    def service_factory(session: Session) -> DetectionOperations:
        return DetectionService(session, audit=audit_factory(session), scope=scope, clock=clock)

    return DetectionRuntime(session_factory, authenticate, service_factory)
