"""NLP + regex name and address screening (FR-03, FR-11): variants a plain ratio misses, and non-matches."""

import pytest

from app.kyc_nlp import address_score, name_score, parse_address
from app.kyc_screening import load_watchlist, screen_address, screen_name

ENTRIES = load_watchlist()


@pytest.mark.parametrize(
    "customer, listed",
    [
        ("Meridian Volkov Holdings", "Volkov Meridian Holdings"),  # reordered tokens
        ("Mr Desmond Argent Trading Company", "Desmond Argent Trading Co"),  # honorific and suffix noise
        ("Volkoff Meridian Holdings", "Volkov Meridian Holdings"),  # phonetic spelling
        ("Ilse Marrow Kantor", "Ilse Marrow-Kantor"),  # hyphen
        ("José Núñez", "Jose Nunez"),  # diacritics
    ],
)
def test_name_variants_score_above_the_default_threshold(customer, listed):
    score, signals = name_score(customer, listed)
    assert 0.9 <= score < 1.0 and signals  # fuzzy never claims an exact match


@pytest.mark.parametrize(
    "customer, listed",
    [
        ("Acme Plumbing Ltd", "Volkov Meridian Holdings"),
        ("Vance", "Mirela Stroud Vance"),  # one shared token is not a match
        ("D. A.", "Desmond Argent"),  # initials alone are never enough
        ("Sanaa Quill", "Sanaa Quill Dorsetti"),
    ],
)
def test_unrelated_or_partial_names_stay_below_the_threshold(customer, listed):
    assert name_score(customer, listed)[0] < 0.9


def test_screen_name_reports_signals_and_catches_a_reordered_listed_name():
    hit = screen_name("Meridian Volkov Holdings", ENTRIES).matches[0]
    assert hit["entity_id"] == "WL-001" and hit["match_type"] == "near" and hit["signals"]
    assert "Meridian Volkov" not in str(hit)  # customer input is never echoed


def test_screen_name_plain_exact_match_has_no_signals_and_is_exact():
    hit = screen_name("Volkov Meridian Holdings", ENTRIES).matches[0]
    assert hit["match_type"] == "exact" and hit["signals"] == []


@pytest.mark.parametrize(
    "customer, listed",
    [
        ("14 Harbour Qy, Testport", "14 Harbour Quay, Testport"),
        ("14 Harbour Quay Testport", "14 Harbour Quay, Testport"),
        ("102 Dock Ln, Fictionville", "102 Dock Lane, Fictionville"),
        ("Flat 3, 12 Mercy St, Vexmoor", "12 Mercy Street, Vexmoor"),
    ],
)
def test_address_variants_match(customer, listed):
    assert address_score(customer, listed)[0] >= 0.85


@pytest.mark.parametrize(
    "customer, listed",
    [
        ("15 Harbour Quay, Testport", "14 Harbour Quay, Testport"),  # different house number
        ("7 Mill Rd, Sampleford", "7 Mill Row, Sampleford"),  # road is not row
        ("1 Unknown Road, Elsewhere", "14 Harbour Quay, Testport"),
        ("14 Harbour Quay, Sampleford", "14 Harbour Quay, Testport"),  # different locality
    ],
)
def test_address_non_matches(customer, listed):
    assert address_score(customer, listed)[0] < 0.85


def test_parse_address_components():
    assert parse_address("Flat 3, 12 Mercy St, Vexmoor, AB1 2CD") == {
        "number": "12", "street": "mercy street", "locality": "vexmoor", "postcode": "ab12cd",
    }


def test_screen_address_uses_the_nlp_score_and_raises_for_an_abbreviated_address():
    result = screen_address("102 Dock Ln, Fictionville", ENTRIES)
    assert result.triggers_alert and result.matches[0]["entity_id"] == "WL-003"
    assert result.matches[0]["signals"]
