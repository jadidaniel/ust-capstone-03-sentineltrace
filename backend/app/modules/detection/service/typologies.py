"""Typology rules ported from ``app/aml_engine.py``: structuring, velocity, card exposure.

The behaviour is the prototype's, now over in-memory transactions instead of DuckDB:

- structuring: DEPOSIT rows with an amount in [low, high], ordered by account, date and txn_id;
  a run is a chain where each deposit is at most one day after the previous; a run of
  ``min_run`` or more is a finding (severity high).
- velocity: for every transaction, count the account's transactions dated in
  [day - window_days, day] (ties on the same day included); the transactions whose count
  reaches ``min_txns`` make one finding per account (severity medium).
- card exposure: a memo with a Luhn-valid card-number candidate; one finding per account
  (severity medium). The memo is read here and never copied out.

Every finding lists only txn_ids from the input, each with its ledger timestamp.
"""

from __future__ import annotations

import uuid
from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from app.modules.ai_gateway.guardrails.middleware import CARD_RE, luhn_ok
from app.modules.detection.schemas.ports import DetectionTransaction
from app.modules.detection.schemas.rules import (
    RULE_CARD_EXPOSURE,
    RULE_STRUCTURING,
    RULE_VELOCITY,
    CardExposureParams,
    StructuringParams,
    VelocityParams,
)


@dataclass(frozen=True)
class RawFinding:
    """A typology result before it is stored. ``timestamps`` align with ``txn_ids``."""

    account_id: uuid.UUID
    account_ref: str
    typology: str
    severity: str
    txn_ids: tuple[str, ...]
    timestamps: tuple[str, ...]
    summary: str

    @property
    def first_timestamp(self) -> str:
        return min(self.timestamps, default="")

    @property
    def last_timestamp(self) -> str:
        return max(self.timestamps, default="")


def _day(timestamp: str) -> date:
    return date.fromisoformat(timestamp[:10])


def detect_structuring(
    transactions: Sequence[DetectionTransaction], params: StructuringParams
) -> list[RawFinding]:
    deposits = sorted(
        (
            t
            for t in transactions
            if t.txn_type == "DEPOSIT" and params.low <= t.amount <= params.high
        ),
        key=lambda t: (t.account_ref, _day(t.timestamp), t.txn_id),
    )
    by_account: dict[uuid.UUID, list[DetectionTransaction]] = defaultdict(list)
    for deposit in deposits:
        by_account[deposit.account_id].append(deposit)

    findings: list[RawFinding] = []
    for items in by_account.values():
        runs: list[list[DetectionTransaction]] = [[items[0]]]
        for item in items[1:]:
            if (_day(item.timestamp) - _day(runs[-1][-1].timestamp)).days <= 1:
                runs[-1].append(item)
            else:
                runs.append([item])
        for run in runs:
            if len(run) < params.min_run:
                continue
            total: Decimal = sum((t.amount for t in run), Decimal(0))
            findings.append(
                RawFinding(
                    account_id=run[0].account_id,
                    account_ref=run[0].account_ref,
                    typology=RULE_STRUCTURING,
                    severity="high",
                    txn_ids=tuple(t.txn_id for t in run),
                    timestamps=tuple(t.timestamp for t in run),
                    summary=(
                        f"{len(run)} cash deposits of ${params.low:,.0f}-${params.high:,.2f} "
                        f"on consecutive days {_day(run[0].timestamp)} to "
                        f"{_day(run[-1].timestamp)}, totalling ${total:,.2f}"
                    ),
                )
            )
    return findings


def detect_velocity(
    transactions: Sequence[DetectionTransaction], params: VelocityParams
) -> list[RawFinding]:
    by_account: dict[uuid.UUID, list[DetectionTransaction]] = defaultdict(list)
    for t in transactions:
        by_account[t.account_id].append(t)

    findings: list[RawFinding] = []
    for account_id in sorted(by_account, key=lambda a: by_account[a][0].account_ref):
        items = by_account[account_id]
        ordinals = sorted(_day(t.timestamp).toordinal() for t in items)
        flagged: list[tuple[DetectionTransaction, int]] = []
        for t in items:
            ordinal = _day(t.timestamp).toordinal()
            count = bisect_right(ordinals, ordinal) - bisect_left(
                ordinals, ordinal - params.window_days
            )
            if count >= params.min_txns:
                flagged.append((t, count))
        if not flagged:
            continue
        flagged.sort(key=lambda pair: pair[0].txn_id)
        findings.append(
            RawFinding(
                account_id=account_id,
                account_ref=items[0].account_ref,
                typology=RULE_VELOCITY,
                severity="medium",
                txn_ids=tuple(t.txn_id for t, _ in flagged),
                timestamps=tuple(t.timestamp for t, _ in flagged),
                summary=(
                    f"Up to {max(n for _, n in flagged)} transactions inside a "
                    f"{params.window_days + 1}-day window (threshold {params.min_txns})"
                ),
            )
        )
    return findings


def detect_card_exposure(
    transactions: Sequence[DetectionTransaction], _params: CardExposureParams
) -> list[RawFinding]:
    hits: dict[uuid.UUID, list[DetectionTransaction]] = {}
    for t in sorted(transactions, key=lambda row: row.txn_id):
        if any(luhn_ok(m.group(0)) for m in CARD_RE.finditer(t.memo or "")):
            hits.setdefault(t.account_id, []).append(t)
    return [
        RawFinding(
            account_id=account_id,
            account_ref=rows[0].account_ref,
            typology=RULE_CARD_EXPOSURE,
            severity="medium",
            txn_ids=tuple(t.txn_id for t in rows),
            timestamps=tuple(t.timestamp for t in rows if t.timestamp),
            summary=f"{len(rows)} memo field(s) contain a card number (masked in all outputs)",
        )
        for account_id, rows in hits.items()
    ]


def run_rule(
    rule_key: str, params: dict[str, Any], transactions: Sequence[DetectionTransaction]
) -> list[RawFinding]:
    """Run one rule with its stored parameters."""
    if rule_key == RULE_STRUCTURING:
        return detect_structuring(transactions, StructuringParams.model_validate(params))
    if rule_key == RULE_VELOCITY:
        return detect_velocity(transactions, VelocityParams.model_validate(params))
    if rule_key == RULE_CARD_EXPOSURE:
        return detect_card_exposure(transactions, CardExposureParams.model_validate(params))
    raise ValueError("unknown_rule_key")
