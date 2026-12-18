"""Row validation, ID-shaped detection and tokenization (FR-ING-01, FR-ING-03, FR-ING-04)."""

import pytest

from app.modules.ingestion.service.identifiers import AccountTokenizer, identifier_kind
from app.modules.ingestion.service.validation import ValidRecord, Violation, validate_row
from tests.ingestion.ingestion_support import (
    row,
    synthetic_aadhaar,
    synthetic_card,
    synthetic_iban,
    synthetic_ssn,
)

TOKENIZER = AccountTokenizer(b"k" * 32)


def _rules(outcome: ValidRecord | list[Violation]) -> set[tuple[str, str]]:
    assert isinstance(outcome, list)
    return {(v.field, v.rule) for v in outcome}


def test_a_clean_row_becomes_a_record() -> None:
    outcome = validate_row(row(), TOKENIZER)
    assert isinstance(outcome, ValidRecord)
    assert outcome.amount_minor == 980000
    assert outcome.account_ref == "ACC-9042"
    assert outcome.ref_kind == "ledger"
    assert outcome.occurred_at.isoformat() == "2026-11-02T00:00:00+00:00"
    assert outcome.occurred_text == "2026-11-02"


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"txn_id": ""}, ("txn_id", "missing_value")),
        ({"txn_id": "bad id!"}, ("txn_id", "invalid_txn_id")),
        ({"date": "02/11/2026"}, ("date", "invalid_timestamp")),
        ({"date": "2026-13-40"}, ("date", "invalid_timestamp")),
        ({"account_id": "not-an-account"}, ("account_id", "invalid_account_id")),
        ({"amount_usd": "-5"}, ("amount_usd", "invalid_amount")),
        ({"amount_usd": "0.00"}, ("amount_usd", "invalid_amount")),
        ({"amount_usd": "12.345"}, ("amount_usd", "invalid_amount")),
        ({"amount_usd": "1e9"}, ("amount_usd", "invalid_amount")),
        ({"txn_type": "BARTER"}, ("txn_type", "invalid_txn_type")),
        ({"channel": "CARRIER_PIGEON"}, ("channel", "invalid_channel")),
        ({"memo": "x" * 501}, ("memo", "field_too_long")),
        ({"memo": "=SUM(A1)"}, ("memo", "unsafe_leading_character")),
        ({"memo": "line\x00break"}, ("memo", "control_character")),
    ],
)
def test_each_rule_quarantines_with_its_code(
    overrides: dict[str, str], expected: tuple[str, str]
) -> None:
    assert expected in _rules(validate_row(row(**overrides), TOKENIZER))


@pytest.mark.parametrize("field", ["memo", "counterparty"])
@pytest.mark.parametrize(
    "value_factory", [synthetic_card, synthetic_aadhaar, synthetic_iban, synthetic_ssn]
)
def test_id_shaped_text_is_masked_not_stored(field: str, value_factory: object) -> None:
    value = value_factory()  # type: ignore[operator]
    outcome = validate_row(row(**{field: f"ref {value} thanks"}), TOKENIZER)
    assert isinstance(outcome, ValidRecord)
    assert outcome.masked_fields == (field,)
    assert value not in repr(outcome)
    assert "[REDACTED:" in getattr(outcome, field)


def test_a_card_or_iban_account_is_tokenized_and_the_raw_value_is_dropped() -> None:
    for value in (synthetic_card(), synthetic_iban()):
        outcome = validate_row(row(account_id=value), TOKENIZER)
        assert isinstance(outcome, ValidRecord)
        assert outcome.ref_kind == "token"
        assert outcome.account_ref.startswith("tok_")
        assert value not in repr(outcome)
        # Stable: the same value always maps to the same account.
        again = validate_row(row(account_id=value, txn_id="X002"), TOKENIZER)
        assert isinstance(again, ValidRecord)
        assert again.account_ref == outcome.account_ref


def test_separators_do_not_change_the_token() -> None:
    card = synthetic_card()
    spaced = " ".join(card[i : i + 4] for i in range(0, len(card), 4))
    a = validate_row(row(account_id=card), TOKENIZER)
    b = validate_row(row(account_id=spaced), TOKENIZER)
    assert isinstance(a, ValidRecord)
    assert isinstance(b, ValidRecord)
    assert a.account_ref == b.account_ref


def test_without_a_key_a_card_account_is_quarantined() -> None:
    outcome = validate_row(row(account_id=synthetic_card()), None)
    assert ("account_id", "tokenization_unavailable") in _rules(outcome)


def test_other_id_numbers_as_account_are_quarantined() -> None:
    for value in (synthetic_aadhaar(), synthetic_ssn()):
        outcome = validate_row(row(account_id=value), TOKENIZER)
        assert ("account_id", "identifier_shaped_value") in _rules(outcome)


def test_violations_never_carry_the_value() -> None:
    card = synthetic_card()
    outcome = validate_row(row(memo=card, account_id=card + "x"), TOKENIZER)
    assert isinstance(outcome, list)
    assert isinstance(outcome, list)
    assert card not in repr(outcome)


def test_a_transaction_id_that_looks_like_a_passport_is_allowed() -> None:
    assert isinstance(validate_row(row(txn_id="T1234567"), TOKENIZER), ValidRecord)
    assert identifier_kind("T1234567") is not None  # but free text with it is flagged


def test_different_tokenization_keys_give_different_tokens() -> None:
    card = synthetic_card()
    assert AccountTokenizer(b"a" * 32).token("card", card) != AccountTokenizer(b"b" * 32).token(
        "card", card
    )


def test_a_short_key_is_refused() -> None:
    with pytest.raises(ValueError, match="at least 16"):
        AccountTokenizer(b"short")
