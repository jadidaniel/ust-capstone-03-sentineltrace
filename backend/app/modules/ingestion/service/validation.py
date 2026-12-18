"""Row validation against the schema contract (FR-ING-01, FR-ING-04). Pure: no database.

A row either becomes a ``ValidRecord`` or a list of ``Violation`` (field and rule code). A
violation never carries the value that caused it.
"""

import hashlib
import json
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation

from app.modules.ingestion.schemas import contract as c
from app.modules.ingestion.service.identifiers import (
    AccountTokenizer,
    account_identifier_kind,
    identifier_kind,
    mask_identifiers,
)

_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_AMOUNT_RE = re.compile(r"\d{1,13}(?:\.\d{1,2})?")
_UNSAFE_LEADING = ("=", "+", "@", "\t", "\r")
# A transaction id such as "T1234567" is legitimate; it is not a passport number.
_TXN_ID_SKIP = frozenset({"passport"})


@dataclass(frozen=True, slots=True)
class Violation:
    field: str
    rule: str


@dataclass(frozen=True, slots=True)
class ValidRecord:
    txn_id: str
    occurred_at: datetime
    occurred_text: str
    account_ref: str
    ref_kind: str  # "ledger" or "token"
    counterparty: str
    txn_type: str
    amount_minor: int
    channel: str
    memo: str
    row_hash: str
    masked_fields: tuple[str, ...] = ()


def _parse_time(text: str) -> datetime | None:
    try:
        if _DATE_RE.fullmatch(text):
            return datetime.combine(date.fromisoformat(text), datetime.min.time(), tzinfo=UTC)
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    parsed = parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)
    return parsed if 2000 <= parsed.year <= 2100 else None


def _text_violations(field: str, value: str, limit: int) -> list[Violation]:
    out: list[Violation] = []
    if len(value) > limit:
        out.append(Violation(field, c.ROW_FIELD_TOO_LONG))
    if any(unicodedata.category(ch) == "Cc" for ch in value):
        out.append(Violation(field, c.ROW_CONTROL_CHARACTER))
    elif value.startswith(_UNSAFE_LEADING):
        out.append(Violation(field, c.ROW_UNSAFE_LEADING))
    return out


def validate_row(
    raw: Mapping[str, str], tokenizer: AccountTokenizer | None
) -> ValidRecord | list[Violation]:
    values = {name: (raw.get(name) or "").strip() for name in c.COLUMNS}
    violations: list[Violation] = []

    for name in ("txn_id", "date", "account_id", "txn_type", "amount_usd", "channel"):
        if not values[name]:
            violations.append(Violation(name, c.ROW_MISSING_VALUE))
    missing = {v.field for v in violations}

    txn_id = values["txn_id"]
    if "txn_id" not in missing:
        if not c.TXN_ID_RE.fullmatch(txn_id):
            violations.append(Violation("txn_id", c.ROW_INVALID_TXN_ID))
        elif identifier_kind(txn_id, skip=_TXN_ID_SKIP) is not None:
            violations.append(Violation("txn_id", c.ROW_IDENTIFIER_SHAPED))

    occurred_at: datetime | None = None
    if "date" not in missing:
        occurred_at = _parse_time(values["date"])
        if occurred_at is None or len(values["date"]) > 40:
            violations.append(Violation("date", c.ROW_INVALID_TIMESTAMP))

    account_ref, ref_kind = "", ""
    if "account_id" not in missing:
        account_ref, ref_kind, found = _account(values["account_id"], tokenizer)
        violations.extend(found)

    txn_type = values["txn_type"].upper()
    if "txn_type" not in missing and txn_type not in c.TXN_TYPES:
        violations.append(Violation("txn_type", c.ROW_INVALID_TXN_TYPE))
    channel = values["channel"].upper()
    if "channel" not in missing and channel not in c.CHANNELS:
        violations.append(Violation("channel", c.ROW_INVALID_CHANNEL))

    amount_minor = 0
    if "amount_usd" not in missing:
        amount_minor = _amount_minor(values["amount_usd"])
        if amount_minor <= 0:
            violations.append(Violation("amount_usd", c.ROW_INVALID_AMOUNT))

    # Free text: an ID-shaped value is masked in place (never stored); the row still loads.
    masked: list[str] = []
    for name, limit in (("counterparty", c.MAX_COUNTERPARTY), ("memo", c.MAX_MEMO)):
        values[name], hits = mask_identifiers(values[name])
        if hits:
            masked.append(name)
        violations.extend(_text_violations(name, values[name], limit))

    if violations or occurred_at is None:
        return violations
    record = {
        "txn_id": txn_id,
        "occurred_text": values["date"],
        "account_ref": account_ref,
        "counterparty": values["counterparty"],
        "txn_type": txn_type,
        "amount_minor": amount_minor,
        "channel": channel,
        "memo": values["memo"],
    }
    # The hash covers the token, never the raw identifier.
    row_hash = hashlib.sha256(json.dumps(record, sort_keys=True).encode("utf-8")).hexdigest()
    return ValidRecord(
        txn_id=txn_id,
        occurred_at=occurred_at,
        occurred_text=values["date"],
        account_ref=account_ref,
        ref_kind=ref_kind,
        counterparty=values["counterparty"],
        txn_type=txn_type,
        amount_minor=amount_minor,
        channel=channel,
        memo=values["memo"],
        row_hash=row_hash,
        masked_fields=tuple(masked),
    )


def _amount_minor(text: str) -> int:
    if not _AMOUNT_RE.fullmatch(text):
        return 0
    try:
        minor = int(Decimal(text).scaleb(2))
    except InvalidOperation:
        return 0
    return minor if 0 < minor <= c.MAX_AMOUNT_MINOR else 0


def _account(value: str, tokenizer: AccountTokenizer | None) -> tuple[str, str, list[Violation]]:
    """Return (reference, kind, violations). A card or IBAN becomes a token."""
    if c.LEDGER_ACCOUNT_RE.fullmatch(value):
        return value, "ledger", []
    kind = account_identifier_kind(value)
    if kind is not None:
        if tokenizer is None:
            return "", "", [Violation("account_id", c.ROW_TOKENIZATION_UNAVAILABLE)]
        return tokenizer.token(kind, value), "token", []
    if identifier_kind(value) is not None:
        return "", "", [Violation("account_id", c.ROW_IDENTIFIER_SHAPED)]
    return "", "", [Violation("account_id", c.ROW_INVALID_ACCOUNT)]
