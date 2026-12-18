"""Alert dedupe (FR-DET-05), finding versions (FR-DET-03) and audit events from a run."""

from __future__ import annotations

from sqlalchemy import func, select

from app.modules.detection.models import AlertDetail, Finding
from app.modules.detection.service.runner import RunSummary
from tests.detection.conftest import World
from tests.detection.support import FakeSource, load_ledger_csv, txn


def _run(world: World, source: FakeSource, batch_id: str | None = None) -> RunSummary:
    with world.session() as session:
        summary = world.service(session).runner.run_batch(
            world.tenant_id, source, batch_id=batch_id
        )
        session.commit()
    return summary


def _counts(world: World) -> tuple[int, int]:
    with world.session() as session:
        alerts = session.scalar(select(func.count()).select_from(AlertDetail))
        findings = session.scalar(select(func.count()).select_from(Finding))
    return alerts, findings


def test_rerunning_a_batch_adds_nothing(world: World) -> None:
    source = FakeSource(load_ledger_csv())
    first = _run(world, source, "b1")
    before = _counts(world)
    second = _run(world, source, "b1")
    assert _counts(world) == before
    assert second.findings_created == 0
    assert second.alerts_created == 0
    assert second.findings_skipped == first.findings_created
    assert before == (6, 6)


def test_a_longer_run_joins_the_open_alert_with_the_union_of_txn_ids(world: World) -> None:
    base = [txn(f"S{i}", f"2026-11-0{i + 2}") for i in range(3)]  # 3 deposits, 2 to 4 Nov
    _run(world, FakeSource(base), "b1")
    grown = [*base, txn("S3", "2026-11-05"), txn("S4", "2026-11-06")]
    summary = _run(world, FakeSource(grown), "b2")
    assert summary.alerts_created == 0
    assert summary.alerts_updated == 1
    with world.session() as session:
        (alert,) = session.scalars(select(AlertDetail).where(AlertDetail.typology == "structuring"))
        assert alert.txn_ids == ["S0", "S1", "S2", "S3", "S4"]
        assert alert.timestamps == [f"2026-11-0{d}" for d in range(2, 7)]
        assert alert.window_end == "2026-11-06"
        assert alert.finding_count == 2


def test_a_later_separate_window_is_a_new_alert(world: World) -> None:
    first = [txn(f"S{i}", f"2026-11-0{i + 2}") for i in range(3)]
    later = [txn(f"L{i}", f"2026-12-0{i + 2}") for i in range(3)]
    _run(world, FakeSource(first), "b1")
    _run(world, FakeSource([*first, *later]), "b2")
    with world.session() as session:
        windows = sorted(
            r.window_start
            for r in session.scalars(
                select(AlertDetail).where(AlertDetail.typology == "structuring")
            )
        )
    assert windows == ["2026-11-02", "2026-12-02"]


def test_another_account_never_joins_the_alert(world: World) -> None:
    rows = [txn(f"P{i}", f"2026-11-0{i + 2}") for i in range(3)]
    rows += [txn(f"Q{i}", f"2026-11-0{i + 2}", account_ref="ACC-0002") for i in range(3)]
    _run(world, FakeSource(rows))
    with world.session() as session:
        refs = sorted(r.account_ref for r in session.scalars(select(AlertDetail)))
    assert refs == ["ACC-0002", "ACC-9042"]


def test_audit_events_for_a_run(world: World) -> None:
    _run(world, FakeSource(load_ledger_csv()), "b1")
    types = world.audit_types()
    assert types.count("detection.alert_raised") == 6
    assert types.count("detection.run_completed") == 1
    # The first run bootstraps the baseline of the three rules.
    assert types.count("detection.rule_version_activated") == 3
    _run(world, FakeSource(load_ledger_csv()), "b1")
    assert world.audit_types().count("detection.alert_raised") == 6


def test_new_rule_version_stamps_new_findings_and_old_ones_keep_theirs(world: World) -> None:
    source = FakeSource(load_ledger_csv())
    _run(world, source, "b1")
    admin1, admin2 = world.users["admin1"], world.users["admin2"]
    with world.session() as session:
        service = world.service(session)
        created = service.create_rule_version(admin1, "structuring", {"min_run": 4})
        service.activate_rule_version(admin2, created.id)
        session.commit()
    _run(world, source, "b2")
    with world.session() as session:
        rows = session.scalars(select(Finding).where(Finding.typology == "structuring")).all()
        versions = sorted((tuple(r.txn_ids), r.rule_version) for r in rows)
    # v2 needs four deposits: ACC-9042 is found again under v2, ACC-3305 (three) is not.
    assert versions == [
        (("T001", "T002", "T003", "T004"), "structuring@v1"),
        (("T001", "T002", "T003", "T004"), "structuring@v2"),
        (("T056", "T057", "T058"), "structuring@v1"),
    ]
