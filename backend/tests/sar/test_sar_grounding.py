# ruff: noqa: PT018  (compact assertions; the checks are independent)
"""Grounding gate (FR-SAR-02): every txn ID, amount and timestamp must exist in the ledger."""

import pytest

from app.modules.sar.service.grounding import GroundingError, check_narrative
from tests.sar.conftest import GOOD_NARRATIVE, make_ledger


def _code(text: str) -> GroundingError:
    with pytest.raises(GroundingError) as raised:
        check_narrative(text, make_ledger())
    return raised.value


def test_grounded_narrative_passes_and_lists_citations() -> None:
    result = check_narrative(GOOD_NARRATIVE, make_ledger())

    assert result.cited_txn_ids == ["T001", "T002", "T003"]
    assert set(result.sections) == {"who", "what", "when", "where", "why"}


def test_fabricated_txn_id_is_refused() -> None:
    error = _code(GOOD_NARRATIVE.replace("T003", "T999"))

    assert (error.code, error.count) == ("unknown_txn_id", 1)


def test_fabricated_amount_is_refused() -> None:
    assert _code(GOOD_NARRATIVE.replace("$9,700.50", "$9,750.00")).code == "ungrounded_amount"


def test_fabricated_date_is_refused() -> None:
    assert _code(GOOD_NARRATIVE.replace("2026-11-04", "2026-11-09")).code == "ungrounded_timestamp"


def test_a_time_of_day_the_ledger_does_not_hold_is_refused() -> None:
    text = GOOD_NARRATIVE.replace("2026-11-04.", "2026-11-04 14:30.")

    assert _code(text).code == "ungrounded_timestamp"


def test_reference_threshold_is_allowed_but_other_round_amounts_are_not() -> None:
    assert check_narrative(GOOD_NARRATIVE, make_ledger())  # $10,000.00 is in the text
    assert _code(GOOD_NARRATIVE.replace("$10,000.00", "$12,000.00")).code == "ungrounded_amount"


def test_narrative_without_citations_is_refused() -> None:
    assert _code("Who: a. What: b. When: c. Where: d. Why: e.").code == "no_citations"


def test_missing_sections_are_named() -> None:
    text = "Who: holder (T001).\nWhat: deposits (T002).\nWhen: 2026-11-02."

    error = _code(text)

    assert error.code == "missing_sections"
    assert error.missing == ("where", "why")


def test_error_never_carries_the_offending_value() -> None:
    error = _code(GOOD_NARRATIVE.replace("T003", "T987"))

    assert "T987" not in str(error) and "T987" not in repr(error.__dict__)
