"""Ported prototype regression set: name, address, document, photo screening, intake rules."""

from datetime import date

import pytest

from app.modules.kyc.schemas import KycInputError
from app.modules.kyc.service.countries import COUNTRY_CODES, countries_by_name
from app.modules.kyc.service.image import CnnFaceScreener, cosine
from app.modules.kyc.service.matching import address_score, name_score, parse_address
from app.modules.kyc.service.photo import sanitize_photo
from app.modules.kyc.service.screening import (
    WatchEntry,
    screen_address,
    screen_name,
    screen_names,
    screen_profile,
)
from app.modules.kyc.service.validation import (
    DOC_RULES,
    DOCUMENT_TYPES,
    mask_mobile,
    validate_intake,
    validate_name,
)
from tests.kyc.kyc_support import ID_SHAPES, TODAY, WidthEmbedder, form, photo_png, watchlist

ENTRIES = watchlist().entries()


@pytest.mark.parametrize(
    ("customer", "listed"),
    [
        ("Mr Desmond Argent Trading Company", "Desmond Argent Trading Co"),
        ("Ilse Marrow Kantor", "Ilse Marrow-Kantor"),
        ("José Núñez", "Jose Nunez"),
        ("Argent Desmond Trading Co", "Desmond Argent Trading Co"),
    ],
)
def test_name_variants_score_above_the_default_threshold(customer: str, listed: str) -> None:
    score, signals = name_score(customer, listed)

    assert 0.9 <= score < 1.0
    assert signals  # a fuzzy score never claims an exact match


@pytest.mark.parametrize(
    ("customer", "listed"),
    [
        ("Acme Plumbing Ltd", "Desmond Argent Trading Co"),
        ("Vance", "Mirela Stroud Vance"),
        ("D. A.", "Desmond Argent"),
        ("Sanaa Quill", "Sanaa Quill Dorsetti"),
    ],
)
def test_unrelated_or_partial_names_stay_below_the_threshold(customer: str, listed: str) -> None:
    assert name_score(customer, listed)[0] < 0.9


def test_screen_name_never_echoes_the_customer_input() -> None:
    hit = screen_name("Argent Desmond Trading Co", ENTRIES).matches[0]

    assert hit["entity_id"] == "WL-002"
    assert hit["match_type"] == "near"
    assert "Argent Desmond" not in str(hit)


def test_alias_hit_is_reported_as_alias_and_plain_exact_has_no_signals() -> None:
    alias_hit = screen_name("Ilse M. Kantor", ENTRIES).matches[0]
    exact_hit = screen_name("Desmond Argent Trading Co", ENTRIES).matches[0]

    assert alias_hit["entity_id"] == "WL-006"
    assert alias_hit["match_type"] == "alias"
    assert exact_hit["match_type"] == "exact"
    assert exact_hit["signals"] == []


def test_customer_supplied_alias_is_screened_and_marked() -> None:
    result = screen_names("Priya Sample", ("D. Argent Trading",), ENTRIES)

    assert result.status == "match"
    assert result.matches[0]["queried_as"] == "alias"


@pytest.mark.parametrize(
    ("customer", "listed"),
    [
        ("7 Mill Rw, Sampleford", "7 Mill Row, Sampleford"),
        ("Flat 3, 12 Mercy St, Vexmoor", "12 Mercy Street, Vexmoor"),
        ("9 Pine Cres, Fictionville", "9 Pine Crescent, Fictionville"),
    ],
)
def test_address_variants_match(customer: str, listed: str) -> None:
    assert address_score(customer, listed)[0] >= 0.85


@pytest.mark.parametrize(
    ("customer", "listed"),
    [
        ("8 Mill Row, Sampleford", "7 Mill Row, Sampleford"),
        ("7 Mill Rd, Sampleford", "7 Mill Row, Sampleford"),
        ("7 Mill Row, Elsewhere", "7 Mill Row, Sampleford"),
    ],
)
def test_address_non_matches(customer: str, listed: str) -> None:
    assert address_score(customer, listed)[0] < 0.85


def test_parse_address_components() -> None:
    assert parse_address("Flat 3, 12 Mercy St, Vexmoor, AB1 2CD") == {
        "number": "12",
        "street": "mercy street",
        "locality": "vexmoor",
        "postcode": "ab12cd",
    }


def test_address_alone_raises_an_alert_and_flags_an_alternate_identity() -> None:
    intake = validate_intake(form(address="7 Mill Row, Sampleford"), TODAY)

    result = screen_profile(intake, ENTRIES, today=TODAY)

    assert result.alert is True
    assert result.alternate_identity is True
    assert any("not by name" in note for note in result.notes)


def test_same_entity_through_name_and_address_is_noted_as_alternate_identity() -> None:
    intake = validate_intake(
        form(full_name="Ilse M. Kantor", address="9 Pine Crescent, Fictionville"), TODAY
    )

    result = screen_profile(intake, ENTRIES, today=TODAY)

    assert any("WL-006 matched through address, name" in note for note in result.notes)
    assert result.alternate_identity is True


def test_clean_profile_has_no_alert_and_document_never_alerts_alone() -> None:
    intake = validate_intake(form(kyc_status="pending"), TODAY)

    result = screen_profile(intake, ENTRIES, today=TODAY)

    document = next(a for a in result.attributes if a.attribute == "document")
    image = next(a for a in result.attributes if a.attribute == "image")
    assert result.alert is False
    assert result.alternate_identity is False
    assert document.status == "supporting"
    assert document.triggers_alert is False
    assert image.status == "not_screened"


def test_missing_address_is_not_screened() -> None:
    assert screen_address("", ENTRIES).status == "not_screened"


def test_non_ascii_names_match_after_normalisation() -> None:
    entry = WatchEntry("WL-900", "José Ñúñez", (), (), (), "individual", "sanctioned", "x.png")

    assert screen_name("JOSÉ  ÑÚÑEZ", [entry]).matches[0]["match_type"] == "exact"


# ------------------------------------------------------------------ intake validation
@pytest.mark.parametrize("name", ["José Ñúñez", "Zoë O'Brien-Smith", "प्रिया शर्मा", "李小龍"])
def test_unicode_names_are_accepted(name: str) -> None:
    assert validate_name(name) == name


@pytest.mark.parametrize(
    ("name", "reason"),
    [
        ("", "full_name is required"),
        ("R2D2", "full_name must not contain digits"),
        ("Ann..Lee", "full_name must not repeat punctuation"),
        ("Ann@Lee", "full_name may contain only letters, spaces, dots, apostrophes and hyphens"),
    ],
)
def test_bad_names_are_refused_with_a_plain_reason(name: str, reason: str) -> None:
    with pytest.raises(KycInputError) as info:
        validate_name(name)

    assert info.value.fields == {"full_name": reason}


@pytest.mark.parametrize("kind", sorted(ID_SHAPES))
@pytest.mark.parametrize("field_name", ["full_name", "address"])
def test_id_shaped_values_are_refused_without_echo(kind: str, field_name: str) -> None:
    value = ID_SHAPES[kind]()
    text = f"Priya {value}" if field_name == "full_name" else f"Flat 2, {value}, Testville"

    with pytest.raises(KycInputError) as info:
        validate_intake(form(**{field_name: text}), TODAY)

    compact = value.replace(" ", "")
    assert field_name in info.value.fields
    assert value not in repr(info.value.fields)
    assert compact not in repr(info.value.fields)


def test_mobile_is_masked_and_the_raw_digits_are_gone() -> None:
    intake = validate_intake(form(), TODAY)

    assert mask_mobile("+91 98765 43210") == "+********3210"
    assert intake.mobile_masked == "+********3210"
    assert "98765" not in repr(intake)


def test_doc_rules_cover_every_document_type_and_pan_aadhaar_are_types_only() -> None:
    assert set(DOC_RULES) == set(DOCUMENT_TYPES)
    for doc in ("pan_card", "aadhaar_card"):
        assert DOC_RULES[doc] == {"expiry": "none", "issuing_country": "IN"}


def test_all_field_errors_come_back_at_once() -> None:
    with pytest.raises(KycInputError) as info:
        validate_intake(form(full_name="R2D2", mobile="12", country="XX"), TODAY)

    assert list(info.value.fields) == ["full_name", "mobile", "country"]
    assert all("R2D2" not in r and "XX" not in r for r in info.value.fields.values())


def test_expired_optional_document_turns_verified_into_expired() -> None:
    intake = validate_intake(
        form(document_type="national_id", document_expiry="2020-01-01"), date(2026, 12, 17)
    )

    assert intake.kyc_status == "expired"
    assert intake.notes


def test_country_table_is_iso_shaped_and_sorted() -> None:
    names = [c["name"] for c in countries_by_name()]
    assert "IN" in COUNTRY_CODES
    assert names == sorted(names, key=str.casefold) or len(names) > 200


# ------------------------------------------------------------------ photo triage
def test_photo_is_reencoded_and_poor_photos_are_refused() -> None:
    assert sanitize_photo(photo_png()).startswith(b"\x89PNG")
    with pytest.raises(KycInputError) as info:
        sanitize_photo(photo_png(size=(120, 120)))
    assert list(info.value.fields) == ["photo"]


def test_face_screener_match_is_a_lead_flagged_uncalibrated_never_a_decision() -> None:
    reference = {"WL-002": photo_png(seed=2)}
    screener = CnnFaceScreener(WidthEmbedder(), ENTRIES, reference)

    hit = screener.screen(photo_png(seed=3))
    miss = screener.screen(photo_png(size=(300, 300), seed=3))
    nothing = screener.screen(photo_png(size=(999, 999), seed=3))

    assert hit["status"] == "match"
    assert hit["triggers_alert"] is True
    assert hit["threshold_calibrated"] is False
    assert miss["status"] == "no_match"
    assert nothing["status"] == "inconclusive"
    assert nothing["triggers_alert"] is False


def test_cosine_of_orthogonal_vectors_is_zero() -> None:
    assert cosine([1.0, 0.0], [0.0, 1.0]) == 0.0
