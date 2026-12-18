"""Idempotency key expiry (24 hours) and the reversible ing_0004 migration."""

from datetime import UTC, datetime, timedelta

from alembic import command
from sqlalchemy import Engine, inspect, select
from sqlalchemy.orm import Session

from app.modules.audit.service import AuditWriter
from app.modules.ingestion.models import IdempotencyKey, LedgerTransaction
from app.modules.ingestion.schemas import TransactionEvent
from app.modules.ingestion.service import IngestionFacade
from tests.ingestion.conftest import admin
from tests.ingestion.ingestion_support import row
from tests.persistence.conftest import (
    Seed,
    alembic_config,
    make_sqlite_memory_engine,
)

INGESTION_TABLES = {
    "account",
    "ingestion_batch",
    "ledger_transaction",
    "ingestion_quarantine",
    "ingestion_idempotency",
}


class _Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


def test_a_key_is_replayed_inside_24_hours_and_expires_after(
    sqlite_engine: Engine, seed: Seed
) -> None:
    clock = _Clock()
    facade = IngestionFacade(
        session_factory=lambda: Session(sqlite_engine), audit_factory=AuditWriter, clock=clock
    )
    who = admin(seed)
    key = "expiry-key-001"

    first_code, first = facade.push_event(who, TransactionEvent(**row(txn_id="K1")), key)
    clock.now += timedelta(hours=23)
    replay_code, replay = facade.push_event(who, TransactionEvent(**row(txn_id="K1")), key)
    assert (replay_code, replay) == (first_code, first)

    clock.now += timedelta(hours=2)
    # Past 24 hours the key is forgotten: the same key may carry a new event.
    code, out = facade.push_event(who, TransactionEvent(**row(txn_id="K2")), key)
    assert code == 201
    assert out.txn_id == "K2"
    assert out.batch_id != first.batch_id
    with Session(sqlite_engine) as db:
        assert len(list(db.scalars(select(LedgerTransaction)))) == 2
        assert len(list(db.scalars(select(IdempotencyKey)))) == 1


def test_downgrade_removes_only_the_ingestion_tables_and_upgrade_restores_them() -> None:
    engine = make_sqlite_memory_engine()
    with engine.begin() as connection:
        command.upgrade(alembic_config(connection), "head")
    assert set(inspect(engine).get_table_names()) >= INGESTION_TABLES

    with engine.begin() as connection:
        command.downgrade(alembic_config(connection), "rag_0003")
    remaining = set(inspect(engine).get_table_names())
    assert not (INGESTION_TABLES & remaining)
    assert {"case", "sar_draft", "kyc_application", "guidance_document"} <= remaining

    with engine.begin() as connection:
        command.upgrade(alembic_config(connection), "ing_0004")
    assert set(inspect(engine).get_table_names()) >= INGESTION_TABLES
    engine.dispose()
