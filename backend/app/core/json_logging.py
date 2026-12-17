"""Structured JSON logs with a field allowlist (TECH_SPEC section 10, PRD NFR-07).

Only the fields in ``ALLOWED_LOG_FIELDS`` reach the output. Any other attribute
passed through ``extra=`` is removed. Exception text and tracebacks are never
written: a failure logs the exception class name as ``error.type``.

Text in ``message`` and in allowed string fields is scanned for card-shaped
numbers (13 to 19 digits that pass the Luhn check) and US SSN shapes; a match is
replaced by ``[REDACTED]``. This is a last line of defence. Callers should still
not put input values in log messages.

Standard library only.
"""

import json
import logging
import re
from datetime import UTC, datetime
from typing import Any, Final

ALLOWED_LOG_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "error.type",
        "guardrail.control",
        "guardrail.decision",
        "job.queue",
        "tenant.id",
        "case.id",
        "actor.id",
        "route",
        "status_class",
        "status_code",
        "duration_ms",
    }
)

REDACTED: Final[str] = "[REDACTED]"
_CARD_CANDIDATE: Final[re.Pattern[str]] = re.compile(r"(?<![\w.])\d(?:[ -]?\d){12,18}(?![\w.])")
_SSN_SHAPE: Final[re.Pattern[str]] = re.compile(r"(?<![\w-])\d{3}-\d{2}-\d{4}(?![\w-])")


def _luhn_valid(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char)
        if index % 2 == 1:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return total % 10 == 0


def _redact_card(match: re.Match[str]) -> str:
    digits = re.sub(r"[ -]", "", match.group(0))
    if 13 <= len(digits) <= 19 and _luhn_valid(digits):
        return REDACTED
    return match.group(0)


def redact_text(text: str) -> str:
    """Replace card-shaped (Luhn-valid) and SSN-shaped values with ``[REDACTED]``."""
    redacted = _CARD_CANDIDATE.sub(_redact_card, text)
    return _SSN_SHAPE.sub(REDACTED, redacted)


class JsonLogFormatter(logging.Formatter):
    """One JSON object per record, containing allowlisted fields only."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(
                timespec="milliseconds"
            ),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_text(record.getMessage()),
        }
        if record.exc_info and record.exc_info[0] is not None:
            payload["error.type"] = record.exc_info[0].__name__
        for field in ALLOWED_LOG_FIELDS:
            if field in payload or field not in record.__dict__:
                continue
            value = record.__dict__[field]
            if isinstance(value, str):
                payload[field] = redact_text(value)
            elif value is None or isinstance(value, bool | int | float):
                payload[field] = value
        return json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)


_HANDLER_MARK: Final[str] = "_sentinel_json_handler"


def configure_json_logging(level: int = logging.INFO) -> None:
    """Attach a JSON stream handler to the root logger once; safe to call repeatedly."""
    root = logging.getLogger()
    if any(getattr(handler, _HANDLER_MARK, False) for handler in root.handlers):
        return
    handler = logging.StreamHandler()
    handler.setFormatter(JsonLogFormatter())
    setattr(handler, _HANDLER_MARK, True)
    root.addHandler(handler)
    root.setLevel(level)
