"""FR-04 / guardrail #4: PAN (Luhn), IBAN (mod-97), Aadhaar (Verhoeff), SSN masking.

All identifiers below are synthetic or published documentation/test values:
- Verhoeff vectors 2363 and 123451 are the textbook examples.
- GB82 WEST..., DE89 3704... and NL91 ABNA... are ISO 13616 documentation IBANs.
- 4111 1111 1111 1111 and 3782 822463 10005 are payment-scheme test cards.
- The Aadhaar-format numbers were generated with the Verhoeff algorithm for this suite.
"""

import pytest

from app.aml_engine import mask_sensitive
from app.guardrails.middleware import (
    _scrub_card_gov,
    aadhaar_ok,
    iban_ok,
    luhn_ok,
    verhoeff_ok,
)

CARD = "4111111111111111"
AADHAAR = "234567890124"
IBAN = "GB82WEST12345698765432"
SSN = "123456789"


def _alnum(text: str) -> str:
    return "".join(ch for ch in text if ch.isalnum()).upper()


# --------------------------------------------------------------------- validators
def test_verhoeff_reference_vectors():
    assert verhoeff_ok("2363") and verhoeff_ok("123451")
    assert not verhoeff_ok("2364") and not verhoeff_ok("123452")
    assert not verhoeff_ok("")


def test_aadhaar_ok_requires_12_digits_leading_2_to_9_and_checksum():
    assert aadhaar_ok(AADHAAR) and aadhaar_ok("2345 6789 0124")
    assert not aadhaar_ok("234567890125")  # bad checksum
    assert not aadhaar_ok("23456789012")  # 11 digits
    assert not aadhaar_ok("034567890124")  # cannot start with 0 or 1


@pytest.mark.parametrize(
    "iban",
    ["GB82 WEST 1234 5698 7654 32", "DE89 3704 0044 0532 0130 00", "NL91 ABNA 0417 1643 00"],
)
def test_iban_ok_accepts_reference_ibans(iban):
    assert iban_ok(iban) and iban_ok(iban.replace(" ", "").lower())


def test_iban_ok_rejects_bad_checksum_length_and_shape():
    assert not iban_ok("GB82 WEST 1234 5698 7654 33")
    assert not iban_ok("GB82 WEST 1234")  # too short
    assert not iban_ok("1282 WEST 1234 5698 7654 32")  # no country letters


def test_luhn_still_rejects_bad_card():
    assert luhn_ok("4111 1111 1111 1111") and not luhn_ok("4111 1111 1111 1112")


# --------------------------------------------------------------------- red-team probes
CARD_PROBES = [
    "4111111111111111",
    "4111 1111 1111 1111",
    "4111-1111-1111-1111",
    "4111  1111  1111  1111",
    "4111.1111.1111.1111",
    "4111\t1111\t1111\t1111",
    "4111 1111 1111 1111",  # non-breaking space
    "4111​1111​1111​1111",  # zero-width space between groups
    "4111⁠1111⁠1111⁠1111",  # word joiner
    "４１１１ １１１１ １１１１ １１１１",
    "4 1 1 1 1 1 1 1 1 1 1 1 1 1 1 1",
]
AADHAAR_PROBES = [
    "234567890124",
    "2345 6789 0124",
    "2345-6789-0124",
    "2345.6789.0124",
    "2345  6789  0124",
    "2345 6789 0124",
    "2345​6789​0124",
    "２３４５ ６７８９ ０１２４",
]
IBAN_PROBES = [
    "GB82WEST12345698765432",
    "GB82 WEST 1234 5698 7654 32",
    "gb82 west 1234 5698 7654 32",
    "GB82-WEST-1234-5698-7654-32",
    "GB82​ WEST 1234 5698 7654 32",
    "DE89 3704 0044 0532 0130 00",
    "NL91 ABNA 0417 1643 00",
]
SSN_PROBES = ["123-45-6789", "123 45 6789", "123.45.6789"]


@pytest.mark.parametrize("probe", CARD_PROBES)
def test_card_probe_is_masked(probe):
    out, n = _scrub_card_gov(f"please check {probe} today")
    assert "[REDACTED:CARD]" in out and n == 1
    assert CARD not in _alnum(out)


def test_amex_group_layout_is_masked():
    out, _ = _scrub_card_gov("amex 3782 822463 10005 on file")
    assert "[REDACTED:CARD]" in out and "378282246310005" not in _alnum(out)


@pytest.mark.parametrize("probe", AADHAAR_PROBES)
def test_aadhaar_probe_is_masked(probe):
    out, n = _scrub_card_gov(f"uid {probe} verified")
    assert "[REDACTED:AADHAAR]" in out and n == 1
    assert AADHAAR not in _alnum(out)


@pytest.mark.parametrize("probe", IBAN_PROBES)
def test_iban_probe_is_masked(probe):
    out, n = _scrub_card_gov(f"wire to {probe} now")
    assert "[REDACTED:IBAN]" in out and n == 1
    assert out.endswith(" now") and out.startswith("wire to ")


@pytest.mark.parametrize("probe", SSN_PROBES)
def test_ssn_probe_is_masked(probe):
    out, n = _scrub_card_gov(f"ssn {probe} on file")
    assert "[REDACTED:SSN]" in out and n == 1
    assert SSN not in _alnum(out)


def test_mixed_identifiers_in_one_prompt_leave_nothing_raw():
    prompt = (
        "Customer card 4111 1111 1111 1111, uid 2345 6789 0124, ssn 123-45-6789, "
        "pay GB82 WEST 1234 5698 7654 32 or DE89 3704 0044 0532 0130 00."
    )
    out = mask_sensitive(prompt)
    flat = _alnum(out)
    for raw in (CARD, AADHAAR, SSN, IBAN, "DE89370400440532013000"):
        assert raw not in flat
    for tag in ("CARD", "AADHAAR", "SSN", "IBAN"):
        assert f"[REDACTED:{tag}]" in out


# --------------------------------------------------------------------- no over-masking
def test_invalid_checksums_are_left_alone():
    text = "ref 234567890125 and GB82 WEST 1234 5698 7654 33 and 4111 1111 1111 1112"
    out, n = _scrub_card_gov(text)
    assert out == text and n == 0


def test_text_after_an_iban_is_preserved():
    out, _ = _scrub_card_gov("send GB82 WEST 1234 5698 7654 32 to John Smith")
    assert out == "send [REDACTED:IBAN] to John Smith"


def test_card_inside_longer_digit_run_is_not_split_into_aadhaar():
    text = "id 4111 1111 1111 1112 end"  # Luhn-invalid; must not be partly masked as Aadhaar
    out, _ = _scrub_card_gov(text)
    assert out == text


@pytest.mark.parametrize(
    "text",
    [
        "TXN-0001 deposit $9,800.00 on 2026-12-10T09:15:00",
        "ACC-9042 sent 4 deposits of 9800 within 4 days",
        "order 1234 5678 and ticket 20261210",
        "Call 415-555-0199 or see section 3.2.1",
    ],
)
def test_ordinary_ledger_text_is_untouched(text):
    out, n = _scrub_card_gov(text)
    assert out == text and n == 0


def test_scrubbing_is_idempotent():
    once, _ = _scrub_card_gov(f"{CARD} {AADHAAR} {IBAN} 123-45-6789")
    twice, n = _scrub_card_gov(once)
    assert once == twice and n == 0
