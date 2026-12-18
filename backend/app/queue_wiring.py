"""Queue wiring (ADR-004): builds the Celery app, outbox relay and ``CeleryDraftQueue``.

Outside ``app/modules`` for the same reason as ``composition.py``: it sees the settings and
more than one module. ``compose`` calls ``build_celery_queue`` only when ``QUEUE_BACKEND`` is
``celery``; the worker process (``app/worker.py``) calls it to register the tasks.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from celery import Celery
from sqlalchemy.orm import Session

from app.core.celery_app import make_celery
from app.core.outbox import OutboxRelay
from app.core.settings import Settings, SettingsError
from app.modules.sar.service.worker import LEASE, DraftingWorker
from app.sar_celery import CeleryDraftQueue, make_publisher, register_tasks


@dataclass(frozen=True)
class CeleryStack:
    app: Celery
    queue: CeleryDraftQueue
    relay: OutboxRelay


def build_celery_queue(
    settings: Settings,
    session_factory: Callable[[], Session],
    worker: DraftingWorker,
    *,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    app: Celery | None = None,
) -> CeleryStack:
    """``app`` overrides the Celery app (tests pass an in-memory or eager one)."""
    if app is None:
        url = settings.redis_url_value()
        if url is None:
            raise SettingsError("QUEUE_BACKEND=celery needs REDIS_URL or REDIS_URL_FILE")
        app = make_celery(
            broker_url=url.get_secret_value(),
            lease_s=int(LEASE.total_seconds()),
            visibility_timeout_s=settings.celery_visibility_timeout_s,
        )
    relay = OutboxRelay(session_factory, make_publisher(app), clock=clock)
    queue = CeleryDraftQueue(session_factory, relay, clock=clock)
    register_tasks(
        app, worker=worker, queue=queue, relay=relay, session_factory=session_factory, clock=clock
    )
    return CeleryStack(app=app, queue=queue, relay=relay)
