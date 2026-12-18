"""Celery application factory (ADR-004).

The broker carries messages only. Job state lives in PostgreSQL (``sar_job``), and every
message is written to the outbox first. The settings below are the ones the ADR depends on:

- ``task_acks_late`` plus ``task_reject_on_worker_lost``: a message is acknowledged after the
  task ends, so a worker that dies mid-task leaves it to be redelivered.
- ``broker_transport_options.visibility_timeout`` on Redis: how long an unacknowledged message
  waits before Redis delivers it again. It must be longer than the lease, otherwise a slow but
  healthy job would be delivered a second time while it still runs. The factory refuses a
  value that is not.
- ``task_time_limit`` equal to the lease: a task cannot outlive its lease.
- ``worker_prefetch_multiplier = 1``: long tasks are not reserved ahead by a busy worker.
"""

from __future__ import annotations

from celery import Celery

DRAFTING_QUEUE = "drafting"
MAINTENANCE_QUEUE = "maintenance"

# Redis redelivers an unacknowledged message after this long. Six leases of headroom by default.
DEFAULT_VISIBILITY_TIMEOUT_S = 3600


class QueueConfigError(Exception):
    pass


def make_celery(
    *,
    broker_url: str | None,
    lease_s: int,
    visibility_timeout_s: int = DEFAULT_VISIBILITY_TIMEOUT_S,
    eager: bool = False,
) -> Celery:
    """Build the app. ``broker_url=None`` selects the in-memory transport (tests only)."""
    if visibility_timeout_s <= lease_s:
        raise QueueConfigError("visibility timeout must be longer than the job lease")
    app = Celery("sentineltrace", broker=broker_url or "memory://", set_as_current=False)
    app.conf.update(
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        worker_prefetch_multiplier=1,
        task_ignore_result=True,
        task_serializer="json",
        accept_content=["json"],
        timezone="UTC",
        enable_utc=True,
        task_default_queue=DRAFTING_QUEUE,
        task_time_limit=lease_s,
        task_soft_time_limit=max(lease_s - 30, 1),
        broker_connection_retry_on_startup=True,
        broker_transport_options={"visibility_timeout": visibility_timeout_s},
        task_always_eager=eager,
        task_eager_propagates=eager,
    )
    return app
