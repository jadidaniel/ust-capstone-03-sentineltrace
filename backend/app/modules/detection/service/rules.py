"""Rule versions: create, list, activate with a second approver (FR-DET-01, FR-DET-03)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from app.modules.audit.schemas import AuditEventType, AuditRecorder
from app.modules.detection.models import RuleVersion
from app.modules.detection.repository import RuleVersionRepository
from app.modules.detection.schemas.errors import (
    DetectionConflictError,
    DetectionNotFoundError,
    DetectionValidationError,
)
from app.modules.detection.schemas.ports import RULE_ADMIN_ROLES, Principal
from app.modules.detection.schemas.rules import (
    RULE_KEYS,
    STATUS_ACTIVE,
    STATUS_DRAFT,
    STATUS_SUPERSEDED,
    RuleParamsError,
    baseline_params,
    validate_params,
    version_label,
)
from app.modules.detection.schemas.views import RuleVersionView
from app.modules.detection.service.access import AccessGuard, rule_ref


def to_view(row: RuleVersion) -> RuleVersionView:
    return RuleVersionView(
        id=row.id,
        rule_key=row.rule_key,
        version_no=row.version_no,
        version=version_label(row.rule_key, row.version_no),
        status=row.status,
        is_baseline=row.is_baseline,
        params=dict(row.params),
        author_id=row.author_id,
        approved_by=row.approved_by,
        created_at=row.created_at,
        activated_at=row.activated_at,
    )


class RuleService:
    def __init__(
        self,
        repo: RuleVersionRepository,
        audit: AuditRecorder,
        guard: AccessGuard,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._repo = repo
        self._audit = audit
        self._guard = guard
        self._clock = clock

    # ------------------------------------------------------------------ baseline

    def ensure_baseline(self, tenant_id: uuid.UUID) -> dict[str, RuleVersion]:
        """The active version of every rule. A rule with none gets the built-in baseline.

        The baseline carries the prototype's thresholds, has no author or approver, and is
        recorded in the audit chain as an activation by the system (no actor).
        """
        active: dict[str, RuleVersion] = {}
        for rule_key in RULE_KEYS:
            row = self._repo.active(tenant_id, rule_key)
            if row is None:
                row = RuleVersion(
                    id=uuid.uuid4(),
                    tenant_id=tenant_id,
                    rule_key=rule_key,
                    version_no=self._repo.next_version_no(tenant_id, rule_key),
                    params=baseline_params(rule_key),
                    status=STATUS_ACTIVE,
                    is_baseline=True,
                    author_id=None,
                    approved_by=None,
                    activated_at=self._clock(),
                )
                self._repo.add(row)
                self._audit.record(
                    tenant_id=tenant_id,
                    actor_id=None,
                    case_id=None,
                    event_type=AuditEventType.DETECTION_RULE_VERSION_ACTIVATED,
                    payload_refs=(rule_ref(row.id),),
                )
            active[rule_key] = row
        return active

    # ------------------------------------------------------------------ admin API

    def list_versions(self, principal: Principal, rule_key: str | None) -> list[RuleVersionView]:
        self._guard.require_role(principal, RULE_ADMIN_ROLES)
        if rule_key is not None and rule_key not in RULE_KEYS:
            raise DetectionValidationError("rule_key", "unknown_rule_key")
        self.ensure_baseline(principal.tenant_id)
        return [to_view(r) for r in self._repo.list_versions(principal.tenant_id, rule_key)]

    def create_version(
        self, principal: Principal, rule_key: str, params: dict[str, Any]
    ) -> RuleVersionView:
        self._guard.require_role(principal, RULE_ADMIN_ROLES)
        try:
            checked = validate_params(rule_key, params)
        except RuleParamsError as exc:
            field = "rule_key" if exc.reason == "unknown_rule_key" else "params"
            raise DetectionValidationError(field, exc.reason) from None
        # The baseline must exist first so a new version never takes number 1.
        self.ensure_baseline(principal.tenant_id)
        row = RuleVersion(
            id=uuid.uuid4(),
            tenant_id=principal.tenant_id,
            rule_key=rule_key,
            version_no=self._repo.next_version_no(principal.tenant_id, rule_key),
            params=checked,
            status=STATUS_DRAFT,
            is_baseline=False,
            author_id=principal.user_id,
            approved_by=None,
        )
        self._repo.add(row)
        self._audit.record(
            tenant_id=principal.tenant_id,
            actor_id=principal.user_id,
            case_id=None,
            event_type=AuditEventType.DETECTION_RULE_VERSION_CREATED,
            payload_refs=(rule_ref(row.id),),
        )
        return to_view(row)

    def activate(self, principal: Principal, rule_id: uuid.UUID) -> RuleVersionView:
        """Make a draft the active version. A second, different person must do it."""
        self._guard.require_role(principal, RULE_ADMIN_ROLES)
        row = self._repo.get(principal.tenant_id, rule_id)
        if row is None:
            raise DetectionNotFoundError
        if row.author_id is not None and row.author_id == principal.user_id:
            self._guard.deny(principal, "four_eyes_required", rule_ref(row.id))
        if row.status != STATUS_DRAFT:
            raise DetectionConflictError(
                "already_active" if row.status == STATUS_ACTIVE else "not_a_draft"
            )
        previous = self._repo.active(principal.tenant_id, row.rule_key)
        if previous is not None:
            previous.status = STATUS_SUPERSEDED
            self._repo.flush()
        row.status = STATUS_ACTIVE
        row.approved_by = principal.user_id
        row.activated_at = self._clock()
        self._repo.flush()
        self._audit.record(
            tenant_id=principal.tenant_id,
            actor_id=principal.user_id,
            case_id=None,
            event_type=AuditEventType.DETECTION_RULE_VERSION_ACTIVATED,
            payload_refs=(rule_ref(row.id),),
        )
        return to_view(row)
