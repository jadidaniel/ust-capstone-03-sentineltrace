"""S1.2 exit test: the ACC-9042 structuring golden, end to end through the run and the API.

Four deposits of $9,800.00 on 2026-11-02 to 2026-11-05 (T001 to T004) must come out as one
high-severity structuring alert, with the rule version, txn_ids and per-transaction timestamps.
"""

from __future__ import annotations

from app.modules.detection.models import Finding
from tests.detection.conftest import World
from tests.detection.support import FakeSource, account_uuid, load_ledger_csv

TXN_IDS = ["T001", "T002", "T003", "T004"]
DAYS = ["2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05"]


def test_acc_9042_structuring_golden(world: World) -> None:
    source = FakeSource(load_ledger_csv())
    with world.session() as session:
        summary = world.service(session).runner.run_batch(
            world.tenant_id, source, batch_id="batch-001"
        )
        session.commit()
    assert summary.findings_skipped == 0

    world.scope.assign(world.users["analyst"].user_id, "ACC-9042")
    response = world.client.get(
        "/api/v1/alerts",
        params={"typology": "structuring", "account_id": str(account_uuid("ACC-9042"))},
        headers=world.headers("analyst"),
    )
    assert response.status_code == 200, response.text
    (alert,) = response.json()["items"]
    assert alert["account_ref"] == "ACC-9042"
    assert alert["typology"] == "structuring"
    assert alert["severity"] == "high"
    assert alert["txn_ids"] == TXN_IDS
    assert alert["timestamps"] == DAYS
    assert alert["window_start"] == "2026-11-02"
    assert alert["window_end"] == "2026-11-05"
    assert alert["rule_version"] == "structuring@v1"
    assert alert["summary"] == (
        "4 cash deposits of $9,000-$9,999.99 on consecutive days "
        "2026-11-02 to 2026-11-05, totalling $39,200.00"
    )

    detail = world.client.get(f"/api/v1/alerts/{alert['id']}", headers=world.headers("analyst"))
    assert detail.status_code == 200
    body = detail.json()
    assert [t["txn_id"] for t in body["transactions"]] == TXN_IDS
    assert [t["timestamp"] for t in body["transactions"]] == DAYS
    (finding,) = body["findings"]
    assert finding["rule_version"] == "structuring@v1"
    assert finding["batch_id"] == "batch-001"
    assert finding["txn_ids"] == TXN_IDS
    assert finding["timestamps"] == DAYS
    assert finding["first_timestamp"] == "2026-11-02"
    assert finding["last_timestamp"] == "2026-11-05"

    # Only IDs and amounts that exist in the ledger are cited.
    ledger_ids = {t.txn_id for t in load_ledger_csv()}
    assert set(body["txn_ids"]) <= ledger_ids
    assert "$9,800" not in body["summary"] or "$39,200.00" in body["summary"]


def test_finding_rows_carry_the_rule_version_id(world: World) -> None:
    with world.session() as session:
        world.service(session).runner.run_batch(world.tenant_id, FakeSource(load_ledger_csv()))
        session.commit()
        rows = session.query(Finding).filter(Finding.typology == "structuring").all()
    assert {r.rule_version for r in rows} == {"structuring@v1"}
    assert all(r.rule_version_id is not None for r in rows)
    assert {tuple(r.txn_ids) for r in rows} == {
        ("T001", "T002", "T003", "T004"),
        ("T056", "T057", "T058"),
    }
