# ruff: noqa: PT018  (compact assertions; the checks are independent)
"""Transactional outbox and relay (ADR-004): atomic with the state change, ordered per aggregate."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.core.outbox import OutboxMessage, OutboxRelay, OutboxRow, add_outbox
from tests.persistence.conftest import sqlite_engine  # noqa: F401
from tests.queue.conftest import FakeBroker

NOW = datetime(2026, 12, 18, tzinfo=UTC)
TENANT = uuid.uuid4()


def _add(session: Session, aggregate: uuid.UUID, key: str, **kw: bool) -> OutboxRow:
    return add_outbox(
        session,
        tenant_id=TENANT,
        aggregate_type="sar_job",
        aggregate_id=aggregate,
        queue="drafting",
        task="sar.run_draft_job",
        payload={"job_id": str(aggregate), "key": key},
        dedupe_key=key,
        now=NOW,
        **kw,
    )


def test_outbox_row_rolls_back_with_the_transaction(sqlite_engine: Engine) -> None:  # noqa: F811
    with Session(sqlite_engine) as session:
        _add(session, uuid.uuid4(), "k1")
        session.rollback()
    with Session(sqlite_engine) as session:
        assert session.scalars(select(OutboxRow)).all() == []


def test_same_dedupe_key_returns_the_first_row(sqlite_engine: Engine) -> None:  # noqa: F811
    agg = uuid.uuid4()
    with Session(sqlite_engine) as session:
        first = _add(session, agg, "k1")
        again = _add(session, agg, "k1")
        session.commit()
        assert first.seq == again.seq
        assert len(session.scalars(select(OutboxRow)).all()) == 1


def test_relay_publishes_in_order_and_only_once(sqlite_engine: Engine) -> None:  # noqa: F811
    broker = FakeBroker()
    relay = OutboxRelay(lambda: Session(sqlite_engine), broker.publish, clock=lambda: NOW)
    a, b = uuid.uuid4(), uuid.uuid4()
    with Session(sqlite_engine) as session:
        _add(session, a, "a1")
        _add(session, b, "b1")
        _add(session, a, "a2")
        session.commit()

    assert relay.relay_once() == 2  # a1 and b1: one head row per aggregate per round
    assert relay.relay_once() == 1  # a2
    assert relay.relay_once() == 0
    assert [m.payload["key"] for m in broker.messages] == ["a1", "b1", "a2"]


def test_failed_publish_blocks_only_its_aggregate_and_keeps_order(
    sqlite_engine: Engine,  # noqa: F811
) -> None:
    broker = FakeBroker()
    relay = OutboxRelay(lambda: Session(sqlite_engine), broker.publish, clock=lambda: NOW)
    a, b = uuid.uuid4(), uuid.uuid4()
    with Session(sqlite_engine) as session:
        _add(session, a, "a1")
        _add(session, a, "a2")
        _add(session, b, "b1")
        session.commit()

    broker.fail_for.add(a)
    assert relay.relay_once() == 1
    assert [m.payload["key"] for m in broker.messages] == ["b1"]
    with Session(sqlite_engine) as session:
        first = session.scalars(select(OutboxRow).where(OutboxRow.dedupe_key == "a1")).one()
        assert first.published_at is None and first.attempts == 1
        # The error is a class name, never the message (which carried a host name here).
        assert first.last_error == "ConnectionError"

    broker.fail_for.clear()
    for _ in range(3):
        relay.relay_once()
    assert [m.payload["key"] for m in broker.messages] == ["b1", "a1", "a2"]


def test_redeliver_marks_a_published_row_unpublished(sqlite_engine: Engine) -> None:  # noqa: F811
    broker = FakeBroker()
    relay = OutboxRelay(lambda: Session(sqlite_engine), broker.publish, clock=lambda: NOW)
    agg = uuid.uuid4()
    with Session(sqlite_engine) as session:
        _add(session, agg, "k1")
        session.commit()
    relay.relay_once()
    with Session(sqlite_engine) as session:
        _add(session, agg, "k1", redeliver=True)
        session.commit()
    relay.relay_once()
    assert len(broker.messages) == 2
    assert isinstance(broker.messages[0], OutboxMessage)
