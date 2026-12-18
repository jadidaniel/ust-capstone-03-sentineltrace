"""schemas layer of the ingestion module (ARCHITECTURE section 4.1; FR-ING-01 to FR-ING-05).

Requests refuse unknown fields. Problem documents and reports name fields, rows and rules,
never a submitted value (NFR-07). Nothing here imports the repository or the models.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from app.modules.ingestion.schemas.contract import SCHEMA_VERSION

__all__ = [
    "PERMISSIONS",
    "SCHEMA_VERSION",
    "BatchNotFoundError",
    "BatchOut",
    "EventOut",
    "IdempotencyConflictError",
    "IngestionPort",
    "PermissionDeniedError",
    "Principal",
    "QuarantineItem",
    "QuarantineReport",
    "TransactionEvent",
]

_OPERATORS = frozenset({"admin", "platform_operator"})
# Deny by default: an action or role not listed here is refused. Transaction data is C3
# restricted, so analysts and officers read it through cases, not through this module.
PERMISSIONS: dict[str, frozenset[str]] = {
    "load_batch": _OPERATORS,
    "read_batch": frozenset({"admin", "platform_operator", "auditor"}),
    "push_event": _OPERATORS,
}


@dataclass(frozen=True, slots=True)
class Principal:
    """The signed-in caller. Roles come from the database, never from client input."""

    user_id: uuid.UUID
    tenant_id: uuid.UUID
    roles: frozenset[str]


class PermissionDeniedError(Exception):
    pass


class BatchNotFoundError(Exception):
    pass


class IdempotencyConflictError(Exception):
    """The same Idempotency-Key was used with a different request body."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TransactionEvent(_Strict):
    """One transaction pushed by REST. Same contract as a file row, with typed values."""

    txn_id: str = Field(max_length=64)
    date: str = Field(max_length=40)
    account_id: str = Field(max_length=64)
    counterparty: str = Field(default="", max_length=400)
    txn_type: str = Field(max_length=32)
    amount_usd: str = Field(max_length=32)
    channel: str = Field(max_length=32)
    memo: str = Field(default="", max_length=1000)


class BatchOut(BaseModel):
    id: uuid.UUID
    source: str
    source_kind: str
    schema_version: str
    status: Literal["completed", "completed_with_quarantine", "rejected"]
    content_sha256: str
    rows_total: int
    rows_loaded: int
    rows_duplicate: int
    rows_quarantined: int
    # Rule code to row count. Never a value.
    quarantine_by_rule: dict[str, int]
    # Free-text fields where an ID-shaped value was masked in place: field to row count.
    masked_by_field: dict[str, int] = Field(default_factory=dict)
    # For a rejected file: field name, rule and, where one applies, the row number.
    errors: list[dict[str, Any]]
    created_at: datetime


class QuarantineItem(BaseModel):
    row_number: int
    field: str
    rule: str


class QuarantineReport(BaseModel):
    batch_id: uuid.UUID
    total: int
    by_rule: dict[str, int]
    by_field: dict[str, int]
    # Capped; ``truncated`` says whether more rows exist than are listed.
    items: list[QuarantineItem]
    truncated: bool


class EventOut(BaseModel):
    txn_id: str
    batch_id: uuid.UUID
    status: Literal["accepted", "duplicate", "quarantined"]
    errors: list[dict[str, Any]] = Field(default_factory=list)


class IngestionPort(Protocol):
    """What the api layer calls. ``service.facade.IngestionFacade`` implements it."""

    def load_file(
        self,
        principal: Principal,
        *,
        content: bytes,
        source: str,
        file_format: str,
    ) -> BatchOut: ...

    def get_batch(self, principal: Principal, batch_id: uuid.UUID) -> BatchOut: ...

    def quarantine_report(self, principal: Principal, batch_id: uuid.UUID) -> QuarantineReport: ...

    def push_event(
        self, principal: Principal, event: TransactionEvent, idempotency_key: str
    ) -> tuple[int, EventOut]: ...

    def record_denied(self, principal: Principal, action: str) -> None: ...
