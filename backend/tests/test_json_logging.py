"""JSON log formatter: allowlisted fields only, redaction, valid JSON output."""

import io
import json
import logging
from collections.abc import Iterator

import pytest

from app.core.json_logging import (
    ALLOWED_LOG_FIELDS,
    REDACTED,
    JsonLogFormatter,
    configure_json_logging,
    redact_text,
)

CARD = "4111 1111 1111 1111"  # synthetic test number, passes Luhn
PROMPT = "SYNTHETIC-PROMPT: summarise the customer complaint and the transfers"
NARRATIVE = "SYNTHETIC-NARRATIVE: the account moved funds to a shell company"


@pytest.fixture
def log_output() -> Iterator[tuple[logging.Logger, io.StringIO]]:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonLogFormatter())
    logger = logging.getLogger("tests.json_logging")
    logger.handlers = [handler]
    logger.propagate = False
    logger.setLevel(logging.DEBUG)
    yield logger, stream
    logger.handlers = []


def _lines(stream: io.StringIO) -> list[dict[str, object]]:
    return [json.loads(line) for line in stream.getvalue().splitlines() if line]


def test_card_prompt_and_narrative_fields_are_removed(
    log_output: tuple[logging.Logger, io.StringIO],
) -> None:
    logger, stream = log_output

    logger.info(
        "drafting finished",
        extra={
            "case.id": "case-0042",
            "card_number": CARD,
            "prompt": PROMPT,
            "narrative": NARRATIVE,
            "duration_ms": 12.5,
        },
    )

    (line,) = stream.getvalue().splitlines()
    assert "4111" not in line
    assert "SYNTHETIC-PROMPT" not in line
    assert "SYNTHETIC-NARRATIVE" not in line
    payload = json.loads(line)
    assert payload["case.id"] == "case-0042"
    assert payload["duration_ms"] == 12.5
    assert payload["message"] == "drafting finished"
    assert set(payload) <= {"timestamp", "level", "logger", "message"} | ALLOWED_LOG_FIELDS


def test_output_is_valid_json_per_record_and_has_fixed_keys(
    log_output: tuple[logging.Logger, io.StringIO],
) -> None:
    logger, stream = log_output

    logger.warning('quote " and newline\nin message', extra={"tenant.id": 'tenant "a"'})
    logger.error("second record")

    records = _lines(stream)
    assert len(records) == 2
    assert records[0]["level"] == "WARNING"
    assert records[0]["message"] == 'quote " and newline\nin message'
    assert records[0]["tenant.id"] == 'tenant "a"'
    assert records[1]["level"] == "ERROR"
    assert records[1]["logger"] == "tests.json_logging"
    assert str(records[1]["timestamp"]).endswith("+00:00")


def test_card_and_ssn_shapes_in_message_are_redacted(
    log_output: tuple[logging.Logger, io.StringIO],
) -> None:
    logger, stream = log_output

    logger.info(f"card {CARD} and ssn 123-45-6789 seen")

    line = stream.getvalue()
    assert "4111" not in line
    assert "123-45-6789" not in line
    assert REDACTED in json.loads(line)["message"]


def test_allowed_string_field_is_redacted(log_output: tuple[logging.Logger, io.StringIO]) -> None:
    logger, stream = log_output

    logger.info("tagged", extra={"actor.id": f"user {CARD}"})

    assert "4111" not in stream.getvalue()
    assert _lines(stream)[0]["actor.id"] == f"user {REDACTED}"


def test_exception_logs_class_name_not_text_or_traceback(
    log_output: tuple[logging.Logger, io.StringIO],
) -> None:
    logger, stream = log_output

    try:
        raise ValueError(f"model output contained {CARD} and {PROMPT}")
    except ValueError:
        logger.exception("job failed")

    line = stream.getvalue()
    assert "4111" not in line
    assert "SYNTHETIC-PROMPT" not in line
    assert "Traceback" not in line
    payload = json.loads(line)
    assert payload["error.type"] == "ValueError"
    assert payload["message"] == "job failed"


def test_luhn_invalid_digit_run_is_not_redacted() -> None:
    assert redact_text("reference 4111111111111112") == "reference 4111111111111112"


def test_prompt_and_narrative_are_not_allowlisted() -> None:
    assert not {"prompt", "narrative", "card_number", "input", "output"} & ALLOWED_LOG_FIELDS


def test_configure_json_logging_is_idempotent(monkeypatch: pytest.MonkeyPatch) -> None:
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", [])
    monkeypatch.setattr(root, "level", root.level)

    configure_json_logging()
    configure_json_logging()

    marked = [h for h in root.handlers if getattr(h, "_sentinel_json_handler", False)]
    assert len(marked) == 1
    assert isinstance(marked[0].formatter, JsonLogFormatter)
