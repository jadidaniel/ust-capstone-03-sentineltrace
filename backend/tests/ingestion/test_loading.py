"""Batch loading: the seed file, quarantine, lineage, rejection and no raw values (S1.1)."""

# ruff: noqa: F811
import duckdb
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from app.modules.audit.models import AuditEvent
from app.modules.ingestion.models import Account, LedgerTransaction, QuarantineRow
from app.modules.ingestion.service import IngestionFacade
from app.modules.ingestion.service.seed import seed_from_csv
from tests.ingestion.conftest import admin
from tests.ingestion.ingestion_support import (
    SEED_CSV,
    csv_bytes,
    row,
    synthetic_aadhaar,
    synthetic_card,
    synthetic_iban,
)
from tests.persistence.conftest import Seed, seed, session, sqlite_engine  # noqa: F401


def test_seed_file_loads_with_acc_9042(
    facade: IngestionFacade, sqlite_engine: Engine, seed: Seed
) -> None:
    batch = seed_from_csv(facade, tenant_id=seed.tenant_id, actor_id=seed.author_id, path=SEED_CSV)

    assert batch.status == "completed"
    assert batch.rows_total == 67
    assert batch.rows_loaded == 67
    assert batch.rows_quarantined == 0
    # Three rows of the synthetic file carry a card-shaped memo; it is masked, never stored.
    assert batch.masked_by_field == {"memo": 3}
    with Session(sqlite_engine) as db:
        refs = set(db.scalars(select(Account.external_ref)))
        assert refs == {"ACC-1177", "ACC-3305", "ACC-5560", "ACC-8821", "ACC-9042"}
        acc = db.scalars(select(Account).where(Account.external_ref == "ACC-9042")).one()
        txns = list(
            db.scalars(select(LedgerTransaction).where(LedgerTransaction.account_id == acc.id))
        )
        assert len(txns) == 10
        deposits = [t for t in txns if t.amount_minor == 980000 and t.txn_type == "DEPOSIT"]
        assert len(deposits) >= 4


def test_seeding_twice_loads_nothing_new(
    facade: IngestionFacade, sqlite_engine: Engine, seed: Seed
) -> None:
    kwargs = {"tenant_id": seed.tenant_id, "actor_id": seed.author_id, "path": SEED_CSV}
    seed_from_csv(facade, **kwargs)  # type: ignore[arg-type]
    again = seed_from_csv(facade, **kwargs)  # type: ignore[arg-type]

    assert (again.rows_loaded, again.rows_duplicate, again.rows_quarantined) == (0, 67, 0)
    with Session(sqlite_engine) as db:
        assert len(list(db.scalars(select(LedgerTransaction)))) == 67


def test_lineage_is_recorded_on_every_row(
    facade: IngestionFacade, sqlite_engine: Engine, seed: Seed
) -> None:
    batch = seed_from_csv(facade, tenant_id=seed.tenant_id, actor_id=seed.author_id, path=SEED_CSV)

    with Session(sqlite_engine) as db:
        for txn in db.scalars(select(LedgerTransaction)):
            assert txn.batch_id == batch.id
            assert txn.source == "aml_transactions.csv"
            assert txn.schema_version == "1"
            assert txn.loaded_at is not None
            assert len(txn.row_hash) == 64


def test_bad_rows_are_quarantined_and_good_rows_load(
    facade: IngestionFacade, sqlite_engine: Engine, seed: Seed
) -> None:
    rows = [
        row(txn_id="G1"),
        row(txn_id="G2", amount_usd="10.50"),
        row(txn_id="B1", amount_usd="abc"),
        row(txn_id="B2", date="not-a-date", memo=synthetic_card()),
        row(txn_id="B3", txn_type="NOPE", channel="NOPE"),
        row(txn_id="G1", amount_usd="1.00"),  # same id, different content
    ]
    out = facade.load_file(
        admin(seed), content=csv_bytes(rows), source="mixed.csv", file_format="csv"
    )

    assert out.status == "completed_with_quarantine"
    assert (out.rows_total, out.rows_loaded, out.rows_quarantined) == (6, 2, 4)
    assert out.quarantine_by_rule == {
        "invalid_amount": 1,
        "invalid_timestamp": 1,
        "invalid_txn_type": 1,
        "invalid_channel": 1,
        "conflicting_duplicate": 1,
    }
    report = facade.quarantine_report(admin(seed), out.id)
    assert report.total == 4
    assert {item.row_number for item in report.items} == {3, 4, 5, 6}
    assert report.by_field["date"] == 1
    assert synthetic_card() not in report.model_dump_json()


def test_no_raw_identifier_reaches_the_database(
    facade: IngestionFacade, sqlite_engine: Engine, seed: Seed
) -> None:
    card, iban, aadhaar = synthetic_card(), synthetic_iban(), synthetic_aadhaar()
    rows = [
        row(txn_id="C1", account_id=card),
        row(txn_id="C2", account_id=iban),
        row(txn_id="C3", memo=f"id {aadhaar}"),
        row(txn_id="C4", counterparty=f"acct {card}"),
    ]
    out = facade.load_file(
        admin(seed), content=csv_bytes(rows), source="ids.csv", file_format="csv"
    )

    assert (out.rows_loaded, out.rows_quarantined) == (4, 0)
    assert out.masked_by_field == {"memo": 1, "counterparty": 1}
    with Session(sqlite_engine) as db:
        refs = list(db.scalars(select(Account.external_ref)))
        tokens = [r for r in refs if r != "ACC-9042"]
        assert len(tokens) == 2
        assert all(r.startswith("tok_") for r in tokens)
        dump = []
        for table in (
            "account",
            "ingestion_batch",
            "ledger_transaction",
            "ingestion_quarantine",
            "audit_event",
        ):
            dump.extend(str(r) for r in db.execute(text(f"SELECT * FROM {table}")))  # noqa: S608
    blob = "\n".join(dump)
    for raw in (card, iban, aadhaar):
        assert raw not in blob


def test_header_that_breaks_the_contract_rejects_the_whole_file(
    facade: IngestionFacade, sqlite_engine: Engine, seed: Seed
) -> None:
    header = [
        "txn_id",
        "date",
        "account_id",
        "counterparty",
        "txn_type",
        "channel",
        "memo",
        "extra",
    ]
    out = facade.load_file(
        admin(seed),
        content=csv_bytes([row()], header=header),
        source="bad.csv",
        file_format="csv",
    )

    assert out.status == "rejected"
    assert {"field": "amount_usd", "rule": "missing_column"} in out.errors
    assert {"field": "extra", "rule": "unexpected_column"} in out.errors
    with Session(sqlite_engine) as db:
        assert list(db.scalars(select(LedgerTransaction))) == []


def test_empty_unreadable_and_unsupported_files_are_rejected(
    facade: IngestionFacade, seed: Seed
) -> None:
    for content, fmt, rule in (
        (b"", "csv", "empty_file"),
        (b"\xff\xfe\x00bad", "csv", "unreadable_file"),
        (b"not parquet", "parquet", "unreadable_file"),
        (b"a,b", "unsupported", "unsupported_format"),
    ):
        out = facade.load_file(admin(seed), content=content, source="f", file_format=fmt)
        assert out.status == "rejected"
        assert out.errors == [{"field": "file", "rule": rule}]


def test_wrong_column_count_row_is_quarantined(facade: IngestionFacade, seed: Seed) -> None:
    good = csv_bytes([row()]).decode()
    out = facade.load_file(
        admin(seed),
        content=(good + "T9,2026-11-02,ACC-9042\n").encode(),
        source="short.csv",
        file_format="csv",
    )
    assert (out.rows_loaded, out.rows_quarantined) == (1, 1)
    assert out.quarantine_by_rule == {"wrong_column_count": 1}


def test_parquet_loads_like_csv(
    facade: IngestionFacade, sqlite_engine: Engine, seed: Seed, tmp_path: object
) -> None:
    path = f"{tmp_path}/b.parquet"
    con = duckdb.connect()
    con.execute(
        "COPY (SELECT 'P1' AS txn_id, DATE '2026-11-02' AS date, 'ACC-9042' AS account_id, "
        "'Cash deposit' AS counterparty, 'DEPOSIT' AS txn_type, 9800.00::DECIMAL(12,2) AS "
        "amount_usd, 'BRANCH' AS channel, 'memo' AS memo) TO ? (FORMAT PARQUET)",
        [path],
    )
    con.close()
    with open(path, "rb") as handle:
        content = handle.read()

    out = facade.load_file(admin(seed), content=content, source="b.parquet", file_format="parquet")

    assert (out.status, out.rows_loaded, out.source_kind) == ("completed", 1, "parquet")
    with Session(sqlite_engine) as db:
        assert db.scalars(select(LedgerTransaction.amount_minor)).one() == 980000


def test_batch_load_is_audited_and_quarantine_keeps_no_values(
    facade: IngestionFacade, sqlite_engine: Engine, seed: Seed
) -> None:
    out = facade.load_file(
        admin(seed),
        content=csv_bytes([row(), row(txn_id="B", amount_usd="x")]),
        source="a.csv",
        file_format="csv",
    )
    with Session(sqlite_engine) as db:
        event = db.scalars(
            select(AuditEvent).where(AuditEvent.event_type == "ingestion.batch_loaded")
        ).one()
        assert event.payload_ref == f"batch:{out.id}"
        columns = {c.name for c in QuarantineRow.__table__.columns}
        assert columns == {
            "id",
            "tenant_id",
            "batch_id",
            "row_number",
            "field",
            "rule",
            "created_at",
        }
