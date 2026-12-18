"""Persistence for rule versions, findings and alert details.

Every read takes a tenant ID. List queries take the set of account IDs the caller may see (or
None for all accounts), so the account filter runs in the query rather than after it.
"""

import uuid
from collections.abc import Collection, Sequence
from datetime import datetime

from sqlalchemy import and_, func, insert, select
from sqlalchemy.orm import Session

from app.modules.detection.models import ALERT_TABLE, AlertDetail, Finding, RuleVersion
from app.modules.detection.schemas.rules import STATUS_ACTIVE


class RuleVersionRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, row: RuleVersion) -> None:
        self._session.add(row)
        self._session.flush()

    def get(self, tenant_id: uuid.UUID, rule_id: uuid.UUID) -> RuleVersion | None:
        return self._session.scalars(
            select(RuleVersion).where(RuleVersion.tenant_id == tenant_id, RuleVersion.id == rule_id)
        ).first()

    def list_versions(self, tenant_id: uuid.UUID, rule_key: str | None) -> Sequence[RuleVersion]:
        statement = select(RuleVersion).where(RuleVersion.tenant_id == tenant_id)
        if rule_key is not None:
            statement = statement.where(RuleVersion.rule_key == rule_key)
        return self._session.scalars(
            statement.order_by(RuleVersion.rule_key, RuleVersion.version_no)
        ).all()

    def active(self, tenant_id: uuid.UUID, rule_key: str) -> RuleVersion | None:
        return self._session.scalars(
            select(RuleVersion).where(
                RuleVersion.tenant_id == tenant_id,
                RuleVersion.rule_key == rule_key,
                RuleVersion.status == STATUS_ACTIVE,
            )
        ).first()

    def next_version_no(self, tenant_id: uuid.UUID, rule_key: str) -> int:
        latest = self._session.scalar(
            select(func.max(RuleVersion.version_no)).where(
                RuleVersion.tenant_id == tenant_id, RuleVersion.rule_key == rule_key
            )
        )
        return (latest or 0) + 1

    def flush(self) -> None:
        self._session.flush()


class AlertRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def insert_alert_row(
        self,
        *,
        alert_id: uuid.UUID,
        tenant_id: uuid.UUID,
        account_id: uuid.UUID,
        rule_version_id: uuid.UUID,
        observed_at: datetime,
    ) -> None:
        self._session.execute(
            insert(ALERT_TABLE).values(
                id=alert_id,
                tenant_id=tenant_id,
                account_id=account_id,
                rule_version_id=rule_version_id,
                observed_at=observed_at,
            )
        )

    def add_detail(self, row: AlertDetail) -> None:
        self._session.add(row)
        self._session.flush()

    def add_finding(self, row: Finding) -> None:
        self._session.add(row)
        self._session.flush()

    def finding_exists(self, tenant_id: uuid.UUID, fingerprint: str) -> bool:
        return (
            self._session.scalar(
                select(Finding.id).where(
                    Finding.tenant_id == tenant_id, Finding.fingerprint == fingerprint
                )
            )
            is not None
        )

    def overlapping_open_alert(
        self,
        tenant_id: uuid.UUID,
        account_id: uuid.UUID,
        typology: str,
        first_day: str,
        last_day: str,
    ) -> AlertDetail | None:
        """The earliest open alert of the same account and typology whose window overlaps."""
        return self._session.scalars(
            select(AlertDetail)
            .where(
                AlertDetail.tenant_id == tenant_id,
                AlertDetail.account_id == account_id,
                AlertDetail.typology == typology,
                AlertDetail.status == "open",
                AlertDetail.window_end >= first_day,
                AlertDetail.window_start <= last_day,
            )
            .order_by(AlertDetail.window_start, AlertDetail.alert_id)
        ).first()

    def get_detail(self, tenant_id: uuid.UUID, alert_id: uuid.UUID) -> AlertDetail | None:
        return self._session.scalars(
            select(AlertDetail).where(
                AlertDetail.tenant_id == tenant_id, AlertDetail.alert_id == alert_id
            )
        ).first()

    def findings_for(self, tenant_id: uuid.UUID, alert_id: uuid.UUID) -> Sequence[Finding]:
        return self._session.scalars(
            select(Finding)
            .where(Finding.tenant_id == tenant_id, Finding.alert_id == alert_id)
            .order_by(Finding.created_at, Finding.id)
        ).all()

    def list_alerts(
        self,
        tenant_id: uuid.UUID,
        *,
        accounts: Collection[uuid.UUID] | None,
        typology: str | None,
        severity: str | None,
        status: str | None,
        account_id: uuid.UUID | None,
        from_day: str | None,
        to_day: str | None,
        offset: int,
        limit: int,
    ) -> Sequence[AlertDetail]:
        conditions = [AlertDetail.tenant_id == tenant_id]
        if accounts is not None:
            if not accounts:
                return []
            conditions.append(AlertDetail.account_id.in_(accounts))
        if typology is not None:
            conditions.append(AlertDetail.typology == typology)
        if severity is not None:
            conditions.append(AlertDetail.severity == severity)
        if status is not None:
            conditions.append(AlertDetail.status == status)
        if account_id is not None:
            conditions.append(AlertDetail.account_id == account_id)
        if from_day is not None:
            conditions.append(AlertDetail.window_end >= from_day)
        if to_day is not None:
            conditions.append(AlertDetail.window_start <= to_day)
        return self._session.scalars(
            select(AlertDetail)
            .where(and_(*conditions))
            .order_by(AlertDetail.window_end.desc(), AlertDetail.alert_id.desc())
            .offset(offset)
            .limit(limit)
        ).all()
