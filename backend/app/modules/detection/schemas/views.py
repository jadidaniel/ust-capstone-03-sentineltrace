"""Request and response types of the detection API (TECH_SPEC section 3.1)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class TransactionRef(BaseModel):
    """A transaction cited by a finding: its ledger ID and ledger timestamp (FR-DET-02)."""

    txn_id: str
    timestamp: str


class FindingView(BaseModel):
    id: uuid.UUID
    rule_version: str
    rule_version_id: uuid.UUID
    batch_id: str | None
    typology: str
    severity: str
    txn_ids: list[str]
    timestamps: list[str]  # aligned with txn_ids
    first_timestamp: str
    last_timestamp: str
    summary: str
    created_at: datetime


class AlertView(BaseModel):
    id: uuid.UUID
    account_id: uuid.UUID
    account_ref: str
    typology: str
    severity: str
    status: str
    window_start: str
    window_end: str
    txn_ids: list[str]
    timestamps: list[str]  # aligned with txn_ids
    finding_count: int
    rule_version: str  # the version that produced the latest finding
    summary: str
    created_at: datetime


class AlertDetailView(AlertView):
    transactions: list[TransactionRef]
    findings: list[FindingView]


class AlertPage(BaseModel):
    items: list[AlertView]
    next_cursor: str | None


@dataclass(frozen=True)
class AlertQuery:
    typology: str | None = None
    severity: str | None = None
    status: str | None = None
    account_id: uuid.UUID | None = None
    from_date: str | None = None  # YYYY-MM-DD, alert window must reach this day or later
    to_date: str | None = None  # YYYY-MM-DD, alert window must start on or before this day
    limit: int = 50
    cursor: str | None = None


class RuleVersionView(BaseModel):
    id: uuid.UUID
    rule_key: str
    version_no: int
    version: str  # for example structuring@v2
    status: str
    is_baseline: bool
    params: dict[str, Any]
    author_id: uuid.UUID | None
    approved_by: uuid.UUID | None
    created_at: datetime
    activated_at: datetime | None


class RuleCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rule_key: str
    params: dict[str, Any] = {}
