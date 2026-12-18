"""Celery adapter for the ``DraftQueue`` port, plus the task definitions (ADR-004).

Flow: the ``sar_job`` row (PostgreSQL, authoritative) is written first. A row in the outbox
table is written in the same transaction when the service is given ``record_in_transaction``
as its ``on_job_created`` hook; otherwise ``enqueue`` writes it right after the job commit, and
a crash between the two is repaired by the reaper (a job left ``queued`` is redelivered). Only
the relay talks to the broker. ``enqueue`` makes one best-effort relay round so a healthy
broker adds no delay; a broker outage leaves rows in the outbox for the periodic relay task.

Idempotency: the task handler is ``DraftingWorker.run``, which claims a job only while it is
``queued``. A duplicate delivery of the same job ID finds it ``running`` or finished and
returns without calling the model. The outbox dedupe key is job ID plus attempt number, so the
reaper's second attempt is a new message and a lost message is redelivered under the same key.
"""

from __future__ import annotations

import contextlib
import logging
import uuid
from collections.abc import Callable
from datetime import UTC, datetime

from celery import Celery
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core.celery_app import DRAFTING_QUEUE, MAINTENANCE_QUEUE
from app.core.outbox import OutboxMessage, OutboxRelay, add_outbox, add_outbox_committed
from app.modules.sar.repository import SarRepository
from app.modules.sar.service.worker import DraftingWorker, requeue_stale_jobs

log = logging.getLogger(__name__)

AGGREGATE = "sar_job"
TASK_RUN = "sar.run_draft_job"
TASK_RELAY = "queue.relay_outbox"
TASK_REAP = "sar.reap_jobs"

RELAY_INTERVAL_S = 5.0
REAP_INTERVAL_S = 60.0
MAX_TASK_RETRIES = 3


def _dedupe_key(job_id: uuid.UUID, attempts: int) -> str:
    return f"{AGGREGATE}:{job_id}:{attempts}"


def _fields(
    tenant_id: uuid.UUID, job_id: uuid.UUID, attempts: int, now: datetime
) -> dict[str, object]:
    return {
        "tenant_id": tenant_id,
        "aggregate_type": AGGREGATE,
        "aggregate_id": job_id,
        "queue": DRAFTING_QUEUE,
        "task": TASK_RUN,
        "payload": {"tenant_id": str(tenant_id), "job_id": str(job_id)},
        "dedupe_key": _dedupe_key(job_id, attempts),
        "now": now,
    }


class CeleryDraftQueue:
    """``DraftQueue`` over the outbox. The Celery app is used only to publish."""

    def __init__(
        self,
        session_factory: Callable[[], Session],
        relay: OutboxRelay,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._session_factory = session_factory
        self._relay = relay
        self._clock = clock

    def record_in_transaction(
        self, session: Session, tenant_id: uuid.UUID, job_id: uuid.UUID
    ) -> None:
        """Hook for ``SarService``: the outbox row commits with the new job row."""
        add_outbox(session, **_fields(tenant_id, job_id, 0, self._clock()))  # type: ignore[arg-type]

    def enqueue(self, tenant_id: uuid.UUID, job_id: uuid.UUID) -> None:
        self._write(tenant_id, job_id, redeliver=False)
        # Best effort: the periodic relay task delivers anything this round could not.
        with contextlib.suppress(Exception):
            self._relay.relay_once()

    def redeliver(self, tenant_id: uuid.UUID, job_id: uuid.UUID) -> None:
        """Send a job again (the reaper). Same attempt number means the message was lost."""
        self._write(tenant_id, job_id, redeliver=True)

    def _write(self, tenant_id: uuid.UUID, job_id: uuid.UUID, *, redeliver: bool) -> None:
        with self._session_factory() as session:
            job = SarRepository(session).get_job(tenant_id, job_id)
            if job is None or job.status != "queued":
                return
            attempts = job.attempts
        add_outbox_committed(
            self._session_factory,
            redeliver=redeliver,
            **_fields(tenant_id, job_id, attempts, self._clock()),
        )


def make_publisher(app: Celery) -> Callable[[OutboxMessage], None]:
    """Relay publisher: one ``send_task`` per outbox row."""

    def publish(message: OutboxMessage) -> None:
        app.send_task(
            message.task,
            kwargs=dict(message.payload),
            queue=message.queue,
            task_id=f"{message.aggregate_id}:{message.seq}",
        )

    return publish


def register_tasks(
    app: Celery,
    *,
    worker: DraftingWorker,
    queue: CeleryDraftQueue,
    relay: OutboxRelay,
    session_factory: Callable[[], Session],
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> None:
    """Define the three tasks on ``app`` and set the beat schedule."""

    @app.task(
        name=TASK_RUN,
        shared=False,
        bind=True,
        autoretry_for=(OperationalError,),
        retry_backoff=True,
        retry_backoff_max=120,
        max_retries=MAX_TASK_RETRIES,
    )
    def run_draft_job(self: object, tenant_id: str, job_id: str) -> None:
        # The handler records its own expected failures on the job row and does not raise.
        # An unexpected database error retries; the job stays ``queued`` until claimed.
        worker.run(uuid.UUID(tenant_id), uuid.UUID(job_id))

    @app.task(name=TASK_RELAY, shared=False)
    def relay_outbox() -> int:
        return relay.relay_once()

    @app.task(name=TASK_REAP, shared=False)
    def reap_jobs() -> int:
        """Return expired leases to queued (``requeue_stale_jobs``) and send them again."""
        pairs = requeue_stale_jobs(session_factory, now=clock())
        for tenant_id, job_id in pairs:
            queue.redeliver(tenant_id, job_id)
        with contextlib.suppress(Exception):
            relay.relay_once()
        return len(pairs)

    app.conf.task_routes = {
        TASK_RUN: {"queue": DRAFTING_QUEUE},
        TASK_RELAY: {"queue": MAINTENANCE_QUEUE},
        TASK_REAP: {"queue": MAINTENANCE_QUEUE},
    }
    app.conf.beat_schedule = {
        "relay-outbox": {"task": TASK_RELAY, "schedule": RELAY_INTERVAL_S},
        "reap-expired-leases": {"task": TASK_REAP, "schedule": REAP_INTERVAL_S},
    }
    del run_draft_job, relay_outbox, reap_jobs  # registered on the app by the decorator
