"""Pure hash-chain rules for audit events (FR-AUD-02).

Each event hashes its own fields together with ``prev_hash``, the hash of the previous
event in the same tenant chain. The first event links to ``GENESIS_HASH``. The hash is
SHA-256 over canonical JSON, so the same record always gives the same hash.

Nothing here touches a database. Error messages name the rule, never a value.
"""

import hashlib
import json
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from app.modules.audit.schemas import AuditEventType

GENESIS_HASH = "0" * 64

_PAYLOAD_REF_RE = re.compile(
    r"^[a-z][a-z_]{0,30}:"
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)
_EVENT_TYPE_RE = re.compile(r"^[a-z][a-z_.]{0,63}$")


class AuditRuleError(ValueError):
    """An audit event breaks a rule. The message names the field and the rule only."""


@dataclass(frozen=True, slots=True)
class ChainRecord:
    """One event as it is hashed and stored."""

    tenant_id: uuid.UUID
    sequence_no: int
    actor_id: uuid.UUID | None
    case_id: uuid.UUID | None
    event_type: str
    payload_ref: str | None
    occurred_at: datetime
    prev_hash: str
    hash: str


@dataclass(frozen=True, slots=True)
class ChainVerification:
    ok: bool
    first_bad_sequence_no: int | None = None
    reason: str | None = None


def validate_event_type(value: str) -> None:
    """Accept only members of the closed ``AuditEventType`` list. The value is never echoed."""
    if not isinstance(value, str) or not _EVENT_TYPE_RE.fullmatch(value):
        raise AuditRuleError("event_type must be lowercase words separated by '_' or '.'")
    try:
        AuditEventType(value)
    except ValueError:
        raise AuditRuleError("event_type is not in the closed AuditEventType list") from None


def validate_payload_ref(value: str | None) -> None:
    """Allow only ``<kind>:<uuid>``. Free text, card numbers and identity values are refused."""
    if value is None:
        return
    if not _PAYLOAD_REF_RE.fullmatch(value):
        raise AuditRuleError("payload_ref must be '<kind>:<uuid>' and carry no other data")


def canonical_time(value: datetime) -> str:
    """UTC ISO-8601 with microseconds. A naive value is taken as UTC.

    SQLite returns naive datetimes, so the same instant must hash the same way on read.
    """
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def compute_hash(record: ChainRecord) -> str:
    """SHA-256 over the canonical JSON of every field except ``hash``."""
    body = {
        "tenant_id": str(record.tenant_id),
        "sequence_no": record.sequence_no,
        "actor_id": None if record.actor_id is None else str(record.actor_id),
        "case_id": None if record.case_id is None else str(record.case_id),
        "event_type": record.event_type,
        "payload_ref": record.payload_ref,
        "occurred_at": canonical_time(record.occurred_at),
        "prev_hash": record.prev_hash,
    }
    encoded = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def build_record(
    *,
    tenant_id: uuid.UUID,
    sequence_no: int,
    prev_hash: str,
    event_type: str,
    occurred_at: datetime,
    actor_id: uuid.UUID | None = None,
    case_id: uuid.UUID | None = None,
    payload_ref: str | None = None,
) -> ChainRecord:
    """Validate the inputs and return the record with its hash filled in."""
    validate_event_type(event_type)
    validate_payload_ref(payload_ref)
    unhashed = ChainRecord(
        tenant_id=tenant_id,
        sequence_no=sequence_no,
        actor_id=actor_id,
        case_id=case_id,
        event_type=event_type,
        payload_ref=payload_ref,
        occurred_at=occurred_at,
        prev_hash=prev_hash,
        hash="",
    )
    return replace(unhashed, hash=compute_hash(unhashed))


def verify_chain(records: Sequence[ChainRecord]) -> ChainVerification:
    """Check one tenant's chain in sequence order.

    Reports the first break: a gap in sequence numbers, a ``prev_hash`` that does not
    link, or a stored ``hash`` that does not match the row's fields.
    """
    if not records:
        return ChainVerification(ok=True)
    if len({record.tenant_id for record in records}) != 1:
        return ChainVerification(ok=False, reason="records span more than one tenant")

    ordered = sorted(records, key=lambda record: record.sequence_no)
    expected_prev = GENESIS_HASH
    for expected_seq, record in enumerate(ordered, start=1):
        if record.sequence_no != expected_seq:
            return ChainVerification(False, expected_seq, "sequence gap or duplicate")
        if record.prev_hash != expected_prev:
            return ChainVerification(False, record.sequence_no, "prev_hash does not link")
        if compute_hash(record) != record.hash:
            return ChainVerification(False, record.sequence_no, "hash does not match row")
        expected_prev = record.hash
    return ChainVerification(ok=True)


def utc_now() -> datetime:
    return datetime.now(UTC)
