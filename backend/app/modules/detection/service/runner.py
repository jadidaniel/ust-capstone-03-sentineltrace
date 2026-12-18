"""One detection run over a batch: rules from the active versions, findings, deduped alerts.

Dedupe (FR-DET-05): a finding joins the open alert of the same account and typology whose
window overlaps its own, and the alert keeps the union of the txn_ids. A finding already stored
under the same rule version, account, typology and txn_ids is skipped, so re-running a batch adds
nothing. The caller owns the transaction and commits after the run.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from app.modules.audit.schemas import AuditEventType, AuditRecorder
from app.modules.detection.models import AlertDetail, Finding
from app.modules.detection.repository import AlertRepository
from app.modules.detection.schemas.ports import TransactionSource
from app.modules.detection.schemas.rules import RULE_KEYS, version_label
from app.modules.detection.service.access import alert_ref
from app.modules.detection.service.rules import RuleService
from app.modules.detection.service.typologies import RawFinding, run_rule

_SEVERITY_RANK = {"low": 0, "medium": 1, "high": 2}


@dataclass(frozen=True)
class RunSummary:
    findings_created: int
    alerts_created: int
    alerts_updated: int
    findings_skipped: int


def fingerprint(rule_version_id: uuid.UUID, finding: RawFinding) -> str:
    material = "|".join(
        [str(rule_version_id), str(finding.account_id), finding.typology, *sorted(finding.txn_ids)]
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _union(
    existing_ids: list[str],
    existing_ts: list[str],
    new_ids: tuple[str, ...],
    new_ts: tuple[str, ...],
) -> tuple[list[str], list[str]]:
    pairs = dict(zip(existing_ids, existing_ts, strict=True))
    pairs.update(zip(new_ids, new_ts, strict=True))
    ordered = sorted(pairs.items(), key=lambda item: (item[1], item[0]))
    return [txn_id for txn_id, _ in ordered], [ts for _, ts in ordered]


class DetectionRunner:
    def __init__(
        self,
        alerts: AlertRepository,
        rules: RuleService,
        audit: AuditRecorder,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._alerts = alerts
        self._rules = rules
        self._audit = audit
        self._clock = clock

    def run_batch(
        self,
        tenant_id: uuid.UUID,
        source: TransactionSource,
        *,
        batch_id: str | None = None,
        actor_id: uuid.UUID | None = None,
    ) -> RunSummary:
        active = self._rules.ensure_baseline(tenant_id)
        transactions = list(source.load(tenant_id, batch_id))
        created = skipped = raised = merged = 0
        for rule_key in RULE_KEYS:
            version = active[rule_key]
            for raw in run_rule(rule_key, dict(version.params), transactions):
                if not raw.txn_ids:
                    continue
                label = version_label(rule_key, version.version_no)
                fp = fingerprint(version.id, raw)
                if self._alerts.finding_exists(tenant_id, fp):
                    skipped += 1
                    continue
                new_alert = self._attach(tenant_id, version.id, label, raw, batch_id, fp)
                created += 1
                if new_alert is None:
                    merged += 1
                else:
                    raised += 1
                    self._audit_alert(tenant_id, actor_id, new_alert, raised=True)
        self._audit.record(
            tenant_id=tenant_id,
            actor_id=actor_id,
            case_id=None,
            event_type=AuditEventType.DETECTION_RUN_COMPLETED,
        )
        return RunSummary(created, raised, merged, skipped)

    # ------------------------------------------------------------------ helpers

    def _attach(
        self,
        tenant_id: uuid.UUID,
        rule_version_id: uuid.UUID,
        label: str,
        raw: RawFinding,
        batch_id: str | None,
        fp: str,
    ) -> uuid.UUID | None:
        """Store the finding and attach it to an alert. Returns the new alert ID, or None when
        the finding joined an existing alert."""
        first_day, last_day = raw.first_timestamp[:10], raw.last_timestamp[:10]
        detail = self._alerts.overlapping_open_alert(
            tenant_id, raw.account_id, raw.typology, first_day, last_day
        )
        new_alert_id: uuid.UUID | None = None
        now = self._clock()
        if detail is None:
            new_alert_id = uuid.uuid4()
            self._alerts.insert_alert_row(
                alert_id=new_alert_id,
                tenant_id=tenant_id,
                account_id=raw.account_id,
                rule_version_id=rule_version_id,
                observed_at=now,
            )
            order = sorted(zip(raw.timestamps, raw.txn_ids, strict=True))
            self._alerts.add_detail(
                AlertDetail(
                    alert_id=new_alert_id,
                    tenant_id=tenant_id,
                    account_id=raw.account_id,
                    account_ref=raw.account_ref,
                    typology=raw.typology,
                    severity=raw.severity,
                    status="open",
                    window_start=first_day,
                    window_end=last_day,
                    txn_ids=[t for _, t in order],
                    timestamps=[ts for ts, _ in order],
                    finding_count=1,
                    rule_version=label,
                    summary=raw.summary,
                    created_at=now,
                    updated_at=now,
                )
            )
            alert_id = new_alert_id
        else:
            alert_id = detail.alert_id
            ids, stamps = _union(
                list(detail.txn_ids), list(detail.timestamps), raw.txn_ids, raw.timestamps
            )
            detail.txn_ids = ids
            detail.timestamps = stamps
            detail.window_start = min(detail.window_start, first_day)
            detail.window_end = max(detail.window_end, last_day)
            if _SEVERITY_RANK[raw.severity] > _SEVERITY_RANK[detail.severity]:
                detail.severity = raw.severity
            detail.finding_count += 1
            detail.rule_version = label
            detail.summary = raw.summary
            detail.updated_at = now
            self._audit_alert(tenant_id, None, alert_id, raised=False)
        self._alerts.add_finding(
            Finding(
                id=uuid.uuid4(),
                tenant_id=tenant_id,
                alert_id=alert_id,
                rule_version_id=rule_version_id,
                rule_version=label,
                batch_id=batch_id,
                account_id=raw.account_id,
                typology=raw.typology,
                severity=raw.severity,
                txn_ids=list(raw.txn_ids),
                timestamps=list(raw.timestamps),
                first_ts=raw.first_timestamp,
                last_ts=raw.last_timestamp,
                summary=raw.summary,
                fingerprint=fp,
                created_at=now,
            )
        )
        return new_alert_id

    def _audit_alert(
        self, tenant_id: uuid.UUID, actor_id: uuid.UUID | None, alert_id: uuid.UUID, *, raised: bool
    ) -> None:
        self._audit.record(
            tenant_id=tenant_id,
            actor_id=actor_id,
            case_id=None,
            event_type=(
                AuditEventType.DETECTION_ALERT_RAISED
                if raised
                else AuditEventType.DETECTION_ALERT_MERGED
            ),
            payload_refs=(alert_ref(alert_id),),
        )
