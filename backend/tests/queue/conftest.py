"""Fixtures for the queue tests (ADR-004): the SAR world with a Celery queue behind the port.

The broker is fake: a publisher that records messages (or raises, to simulate an outage). The
tasks are real Celery tasks registered on an in-memory Celery app and are run with ``apply``,
which runs them in-process the way eager mode does. SQLite is the database. No Redis,
PostgreSQL, Docker or network is used.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import pytest
from celery import Celery
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.core.celery_app import make_celery
from app.core.outbox import OutboxMessage, OutboxRelay, OutboxRow
from app.modules.ai_gateway.guardrails.middleware import GatewayState
from app.modules.audit.service import AuditWriter
from app.modules.sar.api import configure_sar
from app.modules.sar.models import SarJob
from app.modules.sar.service.gateway import AiGatewayClient
from app.modules.sar.service.runtime import build_runtime, build_worker
from app.modules.sar.service.worker import LEASE, DraftingWorker
from app.sar_celery import (
    TASK_RUN,
    CeleryDraftQueue,
    register_tasks,
)
from tests.persistence.conftest import sqlite_engine  # noqa: F401
from tests.sar.conftest import World, make_world


class FakeBroker:
    """Records published messages. ``down`` makes every publish raise, like a broker outage."""

    def __init__(self) -> None:
        self.messages: list[OutboxMessage] = []
        self.down = False
        self.fail_for: set[uuid.UUID] = set()

    def publish(self, message: OutboxMessage) -> None:
        if self.down or message.aggregate_id in self.fail_for:
            raise ConnectionError("broker unreachable: redis://secret-host:6379")
        self.messages.append(message)


@dataclass
class QueueWorld:
    world: World
    app: Celery
    broker: FakeBroker
    queue: CeleryDraftQueue
    relay: OutboxRelay
    worker: DraftingWorker
    engine: Engine
    now: list[datetime] = field(default_factory=lambda: [datetime.now(UTC)])

    def start_job(self, who: str = "analyst", **headers: str) -> str:
        response = self.world.client.post(
            f"/api/v1/cases/{self.world.case_id}/sar-drafts",
            headers=self.world.headers(who, **headers),
        )
        assert response.status_code == 202, response.text
        return str(response.json()["id"])

    def run_task(self, message: OutboxMessage) -> None:
        self.app.tasks[TASK_RUN].apply(kwargs=dict(message.payload), throw=True)

    def deliver_all(self) -> int:
        """Run every message the broker holds, as a worker would. Returns how many."""
        count = 0
        while self.broker.messages:
            self.run_task(self.broker.messages.pop(0))
            count += 1
        return count

    def job(self, job_id: str) -> SarJob:
        with Session(self.engine) as session:
            job = session.get(SarJob, uuid.UUID(job_id))
            assert job is not None
            session.expunge(job)
            return job

    def outbox(self) -> list[OutboxRow]:
        with Session(self.engine) as session:
            rows = list(session.scalars(select(OutboxRow).order_by(OutboxRow.seq)))
            session.expunge_all()
            return rows

    def task(self, name: str) -> Callable[[], object]:
        return lambda: self.app.tasks[name].apply(throw=True).get()


@pytest.fixture
def qworld(sqlite_engine: Engine, tmp_path: Path) -> Iterator[QueueWorld]:  # noqa: F811
    with make_world(sqlite_engine, tmp_path) as world:
        yield build_queue_world(world, sqlite_engine, tmp_path)


def build_queue_world(world: World, engine: Engine, tmp_path: Path) -> QueueWorld:
    def factory() -> Session:
        return Session(engine, expire_on_commit=False)

    clock_now = world.clock_now

    def clock() -> datetime:
        return clock_now[0]

    gateway = AiGatewayClient(
        world.router,  # type: ignore[arg-type]
        GatewayState(audit_path=tmp_path / "queue-gateway-audit.jsonl"),
    )
    worker = build_worker(
        session_factory=factory,
        audit_factory=AuditWriter,
        ledger=world.ledger,
        model=gateway,
        clock=clock,
    )
    broker = FakeBroker()
    relay = OutboxRelay(factory, broker.publish, clock=clock)
    queue = CeleryDraftQueue(factory, relay, clock=clock)
    app = make_celery(broker_url=None, lease_s=int(LEASE.total_seconds()), eager=False)
    register_tasks(
        app, worker=worker, queue=queue, relay=relay, session_factory=factory, clock=clock
    )
    runtime = build_runtime(
        session_factory=factory,
        authenticate=world.runtime.authenticate,
        audit_factory=AuditWriter,
        ledger=world.ledger,
        case_access=world.access,
        queue=queue,
        clock=clock,
        on_job_created=queue.record_in_transaction,
    )
    configure_sar(world.app, runtime)
    return QueueWorld(world, app, broker, queue, relay, worker, engine, clock_now)
