"""REST and upload routes: roles, problem documents, idempotency (FR-ING-01, FR-ING-02)."""

import uuid
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.audit.models import AuditEvent
from app.modules.ingestion.models import LedgerTransaction
from tests.ingestion.conftest import Rig
from tests.ingestion.ingestion_support import SEED_CSV, csv_bytes, row, synthetic_card
from tests.persistence.conftest import seed, session, sqlite_engine  # noqa: F401

BATCHES = "/api/v1/ingestion/batches"
EVENTS = "/api/v1/events/transactions"


def _upload(rig: Rig, content: bytes, name: str = "t.csv", role: str = "admin"):  # noqa: ANN202
    return rig.client.post(
        BATCHES, files={"file": (name, content, "text/csv")}, headers=rig.headers(role)
    )


def test_unauthenticated_is_401_and_unattached_is_503(
    rig: Rig, make_rig: Callable[..., Rig]
) -> None:
    assert rig.client.get(f"{BATCHES}/{uuid.uuid4()}").status_code == 401
    rig.client.app.state.ingestion_service = None  # type: ignore[attr-defined]
    assert (
        rig.client.get(f"{BATCHES}/{uuid.uuid4()}", headers=rig.headers("admin")).status_code == 503
    )


def test_analyst_is_refused_and_the_denial_is_audited(rig: Rig) -> None:
    response = _upload(rig, csv_bytes([row()]), role="analyst")
    assert response.status_code == 403
    with Session(rig.engine) as db:
        events = list(db.scalars(select(AuditEvent.event_type)))
        assert "access.denied" in events
        assert list(db.scalars(select(LedgerTransaction))) == []


def test_upload_seed_file_and_read_the_batch_and_quarantine_report(rig: Rig) -> None:
    created = _upload(rig, SEED_CSV.read_bytes(), name="aml_transactions.csv")
    assert created.status_code == 201
    body = created.json()
    assert body["rows_loaded"] == 67
    assert body["status"] == "completed"

    got = rig.client.get(f"{BATCHES}/{body['id']}", headers=rig.headers("auditor"))
    assert got.status_code == 200
    assert got.json()["rows_total"] == 67
    report = rig.client.get(f"{BATCHES}/{body['id']}/quarantine", headers=rig.headers("admin"))
    assert report.status_code == 200
    assert report.json()["total"] == 0


def test_quarantine_report_has_counts_and_no_values(rig: Rig) -> None:
    card = synthetic_card()
    created = _upload(rig, csv_bytes([row(), row(txn_id="B", amount_usd="x", memo=card)])).json()

    report = rig.client.get(f"{BATCHES}/{created['id']}/quarantine", headers=rig.headers("admin"))
    assert report.json()["by_rule"] == {"invalid_amount": 1}
    assert report.json()["items"] == [
        {"row_number": 2, "field": "amount_usd", "rule": "invalid_amount"}
    ]
    assert card not in report.text
    assert card not in str(created)


def test_a_file_that_breaks_the_contract_is_422_with_field_names(rig: Rig) -> None:
    content = b"txn_id,date\nT1,2026-11-02\n"
    response = _upload(rig, content)

    assert response.status_code == 422
    body = response.json()
    assert {"field": "amount_usd", "reason": "missing_column"} in body["errors"]
    assert "batch_id" in body
    assert "T1" not in response.text


def test_unsupported_extension_is_rejected(rig: Rig) -> None:
    assert _upload(rig, b"x", name="t.xlsx").status_code == 422


def test_other_tenant_cannot_read_a_batch(rig: Rig) -> None:
    created = _upload(rig, csv_bytes([row()])).json()
    other = rig.client.get(
        f"{BATCHES}/{created['id']}", headers=rig.headers("admin", tenant=uuid.uuid4())
    )
    assert other.status_code == 404


def _event(**overrides: str) -> dict[str, str]:
    return row(**overrides)


def test_event_needs_a_key_and_a_role(rig: Rig) -> None:
    assert rig.client.post(EVENTS, json=_event(), headers=rig.headers("admin")).status_code == 400
    headers = {**rig.headers("analyst"), "Idempotency-Key": "key-0000001"}
    assert rig.client.post(EVENTS, json=_event(), headers=headers).status_code == 403
    short = {**rig.headers("admin"), "Idempotency-Key": "x"}
    assert rig.client.post(EVENTS, json=_event(), headers=short).status_code == 422


def test_event_with_unknown_field_is_422(rig: Rig) -> None:
    headers = {**rig.headers("admin"), "Idempotency-Key": "key-0000002"}
    response = rig.client.post(EVENTS, json={**_event(), "ssn": "x"}, headers=headers)
    assert response.status_code == 422


def test_same_key_creates_one_row_and_replays_the_response(rig: Rig) -> None:
    headers = {**rig.headers("admin"), "Idempotency-Key": "key-0000003"}
    first = rig.client.post(EVENTS, json=_event(txn_id="E1"), headers=headers)
    second = rig.client.post(EVENTS, json=_event(txn_id="E1"), headers=headers)

    assert first.status_code == 201
    assert first.json()["status"] == "accepted"
    assert second.status_code == 201
    assert second.json() == first.json()
    with Session(rig.engine) as db:
        assert len(list(db.scalars(select(LedgerTransaction)))) == 1


def test_same_key_with_a_different_body_is_409(rig: Rig) -> None:
    headers = {**rig.headers("admin"), "Idempotency-Key": "key-0000004"}
    rig.client.post(EVENTS, json=_event(txn_id="E2"), headers=headers)
    other = rig.client.post(EVENTS, json=_event(txn_id="E2", amount_usd="5.00"), headers=headers)
    assert other.status_code == 409


def test_new_key_for_an_identical_event_is_a_duplicate_not_a_second_row(rig: Rig) -> None:
    a = {**rig.headers("admin"), "Idempotency-Key": "key-0000005"}
    b = {**rig.headers("admin"), "Idempotency-Key": "key-0000006"}
    rig.client.post(EVENTS, json=_event(txn_id="E3"), headers=a)
    again = rig.client.post(EVENTS, json=_event(txn_id="E3"), headers=b)

    assert again.status_code == 200
    assert again.json()["status"] == "duplicate"
    with Session(rig.engine) as db:
        assert len(list(db.scalars(select(LedgerTransaction)))) == 1


def test_invalid_event_is_422_names_fields_and_stores_no_value(rig: Rig) -> None:
    card = synthetic_card()
    headers = {**rig.headers("admin"), "Idempotency-Key": "key-0000007"}
    bad = rig.client.post(
        EVENTS, json=_event(txn_id="E4", memo=card, amount_usd="x"), headers=headers
    )

    assert bad.status_code == 422
    assert bad.json()["errors"] == [{"field": "amount_usd", "reason": "invalid_amount"}]
    assert card not in bad.text
    replay = rig.client.post(
        EVENTS, json=_event(txn_id="E4", memo=card, amount_usd="x"), headers=headers
    )
    assert replay.status_code == 422


def test_card_account_event_without_a_key_is_refused_with_a_rule(
    make_rig: Callable[..., Rig],
) -> None:
    rig = make_rig(with_tokenizer=False)
    card = synthetic_card()
    headers = {**rig.headers("admin"), "Idempotency-Key": "key-0000008"}
    bad = rig.client.post(EVENTS, json=_event(txn_id="E5", account_id=card), headers=headers)
    assert bad.status_code == 422
    assert bad.json()["errors"][0]["reason"] == "tokenization_unavailable"
    assert card not in bad.text


def test_card_account_event_is_tokenized(rig: Rig) -> None:
    card = synthetic_card()
    headers = {**rig.headers("admin"), "Idempotency-Key": "key-0000009"}
    ok = rig.client.post(EVENTS, json=_event(txn_id="E6", account_id=card), headers=headers)
    assert ok.status_code == 201
    assert card not in ok.text
