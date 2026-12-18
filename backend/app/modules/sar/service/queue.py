"""Queue implementations behind the ``DraftQueue`` port.

ADR-004 (Celery on Redis with a Postgres outbox) is built in ``app/sar_celery.py``, outside
this module because the sar module may not import a broker client. Nothing in this file
depends on a broker. The ``sar_job`` row is the durable state. A queue only delivers a job ID
to a handler. ``InProcessQueue`` runs handlers on a background thread. ``FakeQueue`` is for
tests: it records IDs and runs them only when asked. ``CeleryDraftQueue`` implements the same
one-method port.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

log = logging.getLogger(__name__)

Handler = Callable[[uuid.UUID, uuid.UUID], None]


class FakeQueue:
    """Records jobs. ``run_all`` drains them through the handler, in order."""

    def __init__(self) -> None:
        self.pending: list[tuple[uuid.UUID, uuid.UUID]] = []
        self.handler: Handler | None = None

    def bind(self, handler: Handler) -> None:
        self.handler = handler

    def enqueue(self, tenant_id: uuid.UUID, job_id: uuid.UUID) -> None:
        self.pending.append((tenant_id, job_id))

    def run_all(self) -> int:
        if self.handler is None:
            raise RuntimeError("FakeQueue has no handler bound")
        ran = 0
        while self.pending:
            tenant_id, job_id = self.pending.pop(0)
            self.handler(tenant_id, job_id)
            ran += 1
        return ran


class InProcessQueue:
    """A thread pool in the API process. Suitable for development and a single node."""

    def __init__(self, max_workers: int = 2) -> None:
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="sar-draft")
        self.handler: Handler | None = None

    def bind(self, handler: Handler) -> None:
        self.handler = handler

    def enqueue(self, tenant_id: uuid.UUID, job_id: uuid.UUID) -> None:
        if self.handler is None:
            raise RuntimeError("InProcessQueue has no handler bound")
        self._executor.submit(self._run, self.handler, tenant_id, job_id)

    @staticmethod
    def _run(handler: Handler, tenant_id: uuid.UUID, job_id: uuid.UUID) -> None:
        try:
            handler(tenant_id, job_id)
        except Exception as exc:
            # The handler records its own failure on the job row. Log the type only.
            log.error("drafting handler raised %s", type(exc).__name__)

    def shutdown(self) -> None:
        self._executor.shutdown(wait=True)
