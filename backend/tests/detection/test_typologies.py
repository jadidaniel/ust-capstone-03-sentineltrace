"""Typology rules: parity with the prototype on the shipped synthetic ledger, plus edges."""

from __future__ import annotations

import json
from decimal import Decimal

from app.modules.detection.schemas.rules import (
    CardExposureParams,
    StructuringParams,
    VelocityParams,
)
from app.modules.detection.service.typologies import (
    detect_card_exposure,
    detect_structuring,
    detect_velocity,
)
from tests.detection.support import DATA_DIR, load_ledger_csv, txn


def _prototype_view(findings: list) -> list[dict]:
    return [
        {
            "account_id": f.account_ref,
            "typology": f.typology,
            "severity": f.severity,
            "txn_ids": list(f.txn_ids),
            "timestamps": list(f.timestamps),
            "summary": f.summary,
        }
        for f in findings
    ]


def test_matches_prototype_findings_on_the_shipped_ledger() -> None:
    """``prototype_findings.json`` is ``app.aml_engine.analyze_transactions`` over the same CSV."""
    ledger = load_ledger_csv()
    ported = (
        detect_structuring(ledger, StructuringParams())
        + detect_velocity(ledger, VelocityParams())
        + detect_card_exposure(ledger, CardExposureParams())
    )
    expected = json.loads((DATA_DIR / "prototype_findings.json").read_text())
    assert _prototype_view(ported) == expected


def test_structuring_needs_three_deposits_on_consecutive_days() -> None:
    two = [txn("A1", "2026-11-02"), txn("A2", "2026-11-03")]
    assert detect_structuring(two, StructuringParams()) == []
    gap = [txn("A1", "2026-11-02"), txn("A2", "2026-11-03"), txn("A3", "2026-11-05")]
    assert detect_structuring(gap, StructuringParams()) == []
    three = [txn("A1", "2026-11-02"), txn("A2", "2026-11-03"), txn("A3", "2026-11-04")]
    (finding,) = detect_structuring(three, StructuringParams())
    assert finding.txn_ids == ("A1", "A2", "A3")


def test_structuring_amount_band_is_inclusive_and_deposit_only() -> None:
    rows = [
        txn("B1", "2026-11-02", amount="9000.00"),
        txn("B2", "2026-11-03", amount="9999.99"),
        txn("B3", "2026-11-04", amount="9999.99"),
        txn("B4", "2026-11-05", amount="10000.00"),  # above the band
        txn("B5", "2026-11-05", amount="8999.99"),  # below the band
        txn("B6", "2026-11-05", amount="9500.00", txn_type="WIRE_IN"),  # not a deposit
    ]
    (finding,) = detect_structuring(rows, StructuringParams())
    assert finding.txn_ids == ("B1", "B2", "B3")
    assert "$28,999.98" in finding.summary


def test_structuring_two_runs_on_one_account_make_two_findings() -> None:
    rows = [txn(f"C{i}", f"2026-11-{day:02d}") for i, day in enumerate((2, 3, 4, 20, 21, 22))]
    findings = detect_structuring(rows, StructuringParams())
    assert [f.txn_ids for f in findings] == [("C0", "C1", "C2"), ("C3", "C4", "C5")]


def test_structuring_params_change_the_result() -> None:
    rows = [txn("D1", "2026-11-02"), txn("D2", "2026-11-03")]
    assert detect_structuring(rows, StructuringParams(min_run=2))
    assert not detect_structuring(rows, StructuringParams(low=Decimal("9900")))


def test_velocity_counts_the_window_including_same_day_ties() -> None:
    rows = [txn(f"V{i}", "2026-10-01", txn_type="CARD_PURCHASE", amount="50.00") for i in range(4)]
    (finding,) = detect_velocity(rows, VelocityParams())
    assert finding.txn_ids == ("V0", "V1", "V2", "V3")
    assert finding.severity == "medium"
    assert finding.summary == "Up to 4 transactions inside a 3-day window (threshold 4)"


def test_velocity_window_edge() -> None:
    # The window is the day plus two before it. Days 1..4, one each, never put 4 in a window.
    spread = [txn(f"W{d}", f"2026-10-0{d}", txn_type="CARD_PURCHASE") for d in (1, 2, 3, 4)]
    assert detect_velocity(spread, VelocityParams()) == []
    # A second transaction on day 3 makes four in [day 1, day 3]; only the day-3 rows reach it.
    rows = [*spread[:3], txn("W3b", "2026-10-03", txn_type="CARD_PURCHASE")]
    (finding,) = detect_velocity(rows, VelocityParams())
    assert finding.txn_ids == ("W3", "W3b")
    assert finding.timestamps == ("2026-10-03", "2026-10-03")


def test_velocity_is_per_account() -> None:
    rows = [
        txn(f"X{i}", "2026-10-01", account_ref=f"ACC-{i % 2}", txn_type="CARD_PURCHASE")
        for i in range(6)
    ]
    assert detect_velocity(rows, VelocityParams()) == []


def test_card_exposure_needs_a_luhn_valid_number() -> None:
    rows = [
        txn("E1", "2026-11-01", txn_type="CARD_PURCHASE", memo="Card on file 4111 1111 1111 1111"),
        txn("E2", "2026-11-02", txn_type="CARD_PURCHASE", memo="ref 4111 1111 1111 1112"),
        txn("E3", "2026-11-03", txn_type="CARD_PURCHASE", memo="Alt card 5555 5555 5555 4444"),
        txn("E4", "2026-11-04", txn_type="CARD_PURCHASE", memo="Salary"),
    ]
    (finding,) = detect_card_exposure(rows, CardExposureParams())
    assert finding.txn_ids == ("E1", "E3")
    assert finding.timestamps == ("2026-11-01", "2026-11-03")
    assert "4111" not in finding.summary
    assert "5555" not in finding.summary


def test_every_finding_cites_only_ledger_txn_ids_with_aligned_timestamps() -> None:
    ledger = load_ledger_csv()
    stamps = {t.txn_id: t.timestamp for t in ledger}
    findings = (
        detect_structuring(ledger, StructuringParams())
        + detect_velocity(ledger, VelocityParams())
        + detect_card_exposure(ledger, CardExposureParams())
    )
    assert findings
    for f in findings:
        assert len(f.txn_ids) == len(f.timestamps)
        for txn_id, stamp in zip(f.txn_ids, f.timestamps, strict=True):
            assert stamps[txn_id] == stamp
