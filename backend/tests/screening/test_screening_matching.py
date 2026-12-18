"""Fuzzy match parity with ``aml_engine.screen_hits`` (FR-SCR-01): behaviour intact.

The expected scores below were produced by running the prototype's ``screen_hits`` on the
same synthetic list and counterparties; they are kept as golden values.
"""

import pytest

from app.modules.screening.schemas import Counterparty
from app.modules.screening.service.lists import parse_list_csv
from app.modules.screening.service.matching import screen_counterparties
from tests.screening.conftest import LIST_CSV

NAMES = [r.entity_name for r in parse_list_csv(LIST_CSV)]


def _party(txn: str, name: str) -> Counterparty:
    return Counterparty(account_id=None, txn_id=txn, name=name, timestamp="2026-11-01")


GOLDEN = [
    ("Volkov Meridian Holdings", "Volkov Meridian Holdings", 1.0, "exact"),
    ("  volkov meridian holdings ", "Volkov Meridian Holdings", 1.0, "exact"),
    ("Volkov Meridian Holding", "Volkov Meridian Holdings", 0.9787, "near"),
    ("Riverline Shadow Logistic", "Riverline Shadow Logistics", 0.9804, "near"),
    ("Desmond Argent Trading", "Desmond Argent Trading Co", 0.9362, "near"),
    ("Ilse Marrow Kantor", "Ilse Marrow Kantor", 1.0, "exact"),
    ("Tomas Brindle Okafo", "Tomas Brindle Okafor", 0.9744, "near"),
]


@pytest.mark.parametrize(("name", "entry", "score", "kind"), GOLDEN)
def test_scores_match_the_prototype(name: str, entry: str, score: float, kind: str) -> None:
    (hit,) = screen_counterparties([_party("T1", name)], NAMES)
    assert (hit.entity_name, hit.score, hit.match_type) == (entry, score, kind)
    assert hit.txn_id == "T1"
    assert hit.timestamp == "2026-11-01"


@pytest.mark.parametrize("name", ["Acme Bakery", "", "   ", "Volkov"])
def test_unrelated_and_blank_names_make_no_hit(name: str) -> None:
    assert screen_counterparties([_party("T1", name)], NAMES) == []


def test_threshold_argument_moves_the_cut() -> None:
    parties = [_party("T1", "Volkov Meridian Holding"), _party("T2", "Volkov Meridian Holdings")]
    strict = screen_counterparties(parties, NAMES, 0.99)
    assert [h.txn_id for h in strict] == ["T2"]


def test_threshold_comes_from_the_environment_when_not_given(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SANCTIONS_MATCH_THRESHOLD", "0.99")
    assert screen_counterparties([_party("T1", "Volkov Meridian Holding")], NAMES) == []
    monkeypatch.setenv("SANCTIONS_MATCH_THRESHOLD", "0.5")
    assert len(screen_counterparties([_party("T1", "Volkov Meridian Holding")], NAMES)) == 1


@pytest.mark.parametrize("bad", [0.0, -0.1, 1.5])
def test_threshold_must_be_in_zero_exclusive_to_one(bad: float) -> None:
    with pytest.raises(ValueError, match="threshold"):
        screen_counterparties([_party("T1", "x")], NAMES, bad)


def test_the_first_of_equal_entries_wins() -> None:
    (hit,) = screen_counterparties([_party("T1", "Same Name")], ["Same Name", "same name"])
    assert hit.entity_name == "Same Name"


def test_the_counterparty_is_masked_but_matching_uses_the_raw_name() -> None:
    (hit,) = screen_counterparties(
        [_party("T1", "Ilse Marrow Kantor")], NAMES, mask=lambda text: "[masked]" + text[-3:]
    )
    assert hit.counterparty == "[masked]tor"
    assert hit.match_type == "exact"


def test_the_shared_similarity_helper_is_the_kyc_one() -> None:
    from app.modules.kyc.service import screening as kyc
    from app.modules.screening.service import matching

    assert matching.similarity is kyc.similarity
    assert matching.resolve_threshold is kyc.resolve_threshold
    assert kyc.similarity("abc", "abc") == 1.0
