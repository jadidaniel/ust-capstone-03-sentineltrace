"""Revisions 0001, sar_0002 and rag_0003 on SQLite: up, down, re-up, and agreement with the ORM."""

from typing import Any

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Engine, inspect, text

from app.core.database import Base
from tests.persistence.conftest import alembic_config, make_sqlite_memory_engine

EXPECTED_TABLES = {
    "tenant",
    "app_user",
    "team",
    "team_member",
    "role_assignment",
    "account_assignment",
    "alert",
    "case",
    "case_transition",
    "case_comment",
    "sar_draft",
    "sar_version",
    "approval",
    "filing_record",
    "audit_event",
    # sar_0002: drafting jobs and draft provenance (MVP-1 SAR drafting).
    "sar_draft_meta",
    "sar_job",
}
# rag_0003: guidance corpus, vectors and the per-draft guidance record.
EXPECTED_TABLES |= {
    "guidance_document",
    "guidance_version",
    "guidance_chunk",
    "sar_draft_guidance",
    "sar_draft_guidance_passage",
}
# queue_0004: transactional outbox (ADR-004).
EXPECTED_TABLES |= {"queue_outbox"}
EXPECTED_TABLES |= {"kyc_application", "kyc_attestation", "kyc_risk_rating", "kyc_decision"}
# ing_0004: ingestion (S1.1).
EXPECTED_TABLES |= {
    "account",
    "ingestion_batch",
    "ledger_transaction",
    "ingestion_quarantine",
    "ingestion_idempotency",
}
# cases_scr_0004: case SLA, closure, attachments and screening (S1.3).
EXPECTED_TABLES |= {
    "case_sla",
    "case_closure",
    "case_attachment",
    "screening_list_version",
    "screening_list_entry",
    "screening_hit",
    "screening_disposition",
}
# det_0004: detection rule versions and findings (S1.2).
EXPECTED_TABLES |= {"rule_version", "alert_detail", "finding"}


def _tables(engine: Engine) -> set[str]:
    return set(inspect(engine).get_table_names()) - {"alembic_version"}


def _run(engine: Engine, revision: str, *, down: bool = False) -> None:
    with engine.begin() as connection:
        config = alembic_config(connection)
        if down:
            command.downgrade(config, revision)
        else:
            command.upgrade(config, revision)


def test_upgrade_creates_exactly_the_schema_v1_tables() -> None:
    engine = make_sqlite_memory_engine()
    _run(engine, "head")

    assert _tables(engine) == EXPECTED_TABLES
    engine.dispose()


def test_downgrade_to_base_removes_every_table_and_upgrade_restores_them() -> None:
    engine = make_sqlite_memory_engine()
    _run(engine, "head")

    _run(engine, "base", down=True)
    assert _tables(engine) == set()

    _run(engine, "head")
    assert _tables(engine) == EXPECTED_TABLES
    engine.dispose()


def test_migration_matches_the_orm_models() -> None:
    engine = make_sqlite_memory_engine()
    _run(engine, "head")

    with engine.connect() as connection:
        context = MigrationContext.configure(connection, opts={"compare_type": True})
        differences: list[Any] = compare_metadata(context, Base.metadata)
    engine.dispose()

    assert differences == []


def test_append_only_triggers_exist_on_sqlite() -> None:
    engine = make_sqlite_memory_engine()
    _run(engine, "head")

    with engine.connect() as connection:
        names = set(
            connection.execute(text("SELECT name FROM sqlite_master WHERE type = 'trigger'"))
            .scalars()
            .all()
        )
    engine.dispose()

    assert names == {
        "audit_event_no_update",
        "audit_event_no_delete",
        "sar_version_no_update",
        "sar_version_no_delete",
    }
