"""The alert queue: list with filters and a cursor, and get one alert (FR-DET-02, FR-CASE-03).

Analysts and senior investigators see the alerts of the accounts assigned to them. A Compliance
Officer sees every alert of the tenant. Any other role is refused (deny by default), and the
refusal is an ``access.denied`` audit event. An alert outside the caller's accounts answers 403
for a get and is left out of a list.
"""

from __future__ import annotations

import base64
import binascii
import uuid
from datetime import date

from app.modules.detection.models import AlertDetail, Finding
from app.modules.detection.repository import AlertRepository
from app.modules.detection.schemas.errors import DetectionNotFoundError, DetectionValidationError
from app.modules.detection.schemas.ports import (
    ALERT_ALL_ACCOUNTS_ROLES,
    ALERT_READ_ROLES,
    AccountScope,
    Principal,
)
from app.modules.detection.schemas.rules import RULE_KEYS
from app.modules.detection.schemas.views import (
    AlertDetailView,
    AlertPage,
    AlertQuery,
    AlertView,
    FindingView,
    TransactionRef,
)
from app.modules.detection.service.access import AccessGuard, alert_ref

MAX_LIMIT = 100
SEVERITY_VALUES = ("low", "medium", "high")
STATUS_VALUES = ("open",)


def _alert_view(row: AlertDetail) -> AlertView:
    return AlertView(
        id=row.alert_id,
        account_id=row.account_id,
        account_ref=row.account_ref,
        typology=row.typology,
        severity=row.severity,
        status=row.status,
        window_start=row.window_start,
        window_end=row.window_end,
        txn_ids=list(row.txn_ids),
        timestamps=list(row.timestamps),
        finding_count=row.finding_count,
        rule_version=row.rule_version,
        summary=row.summary,
        created_at=row.created_at,
    )


def _finding_view(row: Finding) -> FindingView:
    return FindingView(
        id=row.id,
        rule_version=row.rule_version,
        rule_version_id=row.rule_version_id,
        batch_id=row.batch_id,
        typology=row.typology,
        severity=row.severity,
        txn_ids=list(row.txn_ids),
        timestamps=list(row.timestamps),
        first_timestamp=row.first_ts,
        last_timestamp=row.last_ts,
        summary=row.summary,
        created_at=row.created_at,
    )


def encode_cursor(offset: int) -> str:
    return base64.urlsafe_b64encode(f"o:{offset}".encode()).decode().rstrip("=")


def decode_cursor(cursor: str) -> int:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
    except (binascii.Error, UnicodeDecodeError):
        raise DetectionValidationError("cursor", "invalid_cursor") from None
    if not raw.startswith("o:") or not raw[2:].isdigit():
        raise DetectionValidationError("cursor", "invalid_cursor")
    return int(raw[2:])


def _check_day(field: str, value: str | None) -> None:
    if value is None:
        return
    try:
        date.fromisoformat(value)
    except ValueError:
        raise DetectionValidationError(field, "invalid_date") from None
    if len(value) != 10:
        raise DetectionValidationError(field, "invalid_date")


class AlertQueueService:
    def __init__(self, alerts: AlertRepository, scope: AccountScope, guard: AccessGuard) -> None:
        self._alerts = alerts
        self._scope = scope
        self._guard = guard

    def _accounts_for(self, principal: Principal) -> frozenset[uuid.UUID] | None:
        """None means every account of the tenant."""
        self._guard.require_role(principal, ALERT_READ_ROLES)
        if principal.roles & ALERT_ALL_ACCOUNTS_ROLES:
            return None
        return self._scope.visible_accounts(principal.tenant_id, principal.user_id)

    def list_alerts(self, principal: Principal, query: AlertQuery) -> AlertPage:
        accounts = self._accounts_for(principal)
        if query.typology is not None and query.typology not in RULE_KEYS:
            raise DetectionValidationError("typology", "unknown_typology")
        if query.severity is not None and query.severity not in SEVERITY_VALUES:
            raise DetectionValidationError("severity", "unknown_severity")
        if query.status is not None and query.status not in STATUS_VALUES:
            raise DetectionValidationError("status", "unknown_status")
        _check_day("from_date", query.from_date)
        _check_day("to_date", query.to_date)
        if not 1 <= query.limit <= MAX_LIMIT:
            raise DetectionValidationError("limit", "out_of_range")
        offset = decode_cursor(query.cursor) if query.cursor else 0
        rows = self._alerts.list_alerts(
            principal.tenant_id,
            accounts=accounts,
            typology=query.typology,
            severity=query.severity,
            status=query.status,
            account_id=query.account_id,
            from_day=query.from_date,
            to_day=query.to_date,
            offset=offset,
            limit=query.limit + 1,
        )
        more = len(rows) > query.limit
        return AlertPage(
            items=[_alert_view(r) for r in rows[: query.limit]],
            next_cursor=encode_cursor(offset + query.limit) if more else None,
        )

    def get_alert(self, principal: Principal, alert_id: uuid.UUID) -> AlertDetailView:
        accounts = self._accounts_for(principal)
        row = self._alerts.get_detail(principal.tenant_id, alert_id)
        if row is None:
            raise DetectionNotFoundError
        if accounts is not None and row.account_id not in accounts:
            self._guard.deny(principal, "account_not_assigned", alert_ref(alert_id))
        findings = self._alerts.findings_for(principal.tenant_id, alert_id)
        base = _alert_view(row)
        return AlertDetailView(
            **base.model_dump(),
            transactions=[
                TransactionRef(txn_id=t, timestamp=ts)
                for t, ts in zip(row.txn_ids, row.timestamps, strict=True)
            ],
            findings=[_finding_view(f) for f in findings],
        )
