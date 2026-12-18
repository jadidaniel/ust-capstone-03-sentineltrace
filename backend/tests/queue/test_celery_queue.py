# ruff: noqa: PT018  (compact assertions; the checks are independent)
"""CeleryDraftQueue end to end with a fake broker: state first, outbox, idempotency, reaper."""

from __future__ import annotations

import json
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.sar.models import SarDraft, SarJob
from app.modules.sar.service.worker import LEASE, MAX_ATTEMPTS
from app.sar_celery import TASK_REAP, TASK_RELAY, TASK_RUN
from tests.queue.conftest import QueueWorld


def test_job_row_and_outbox_row_commit_together_before_the_broker(qworld: QueueWorld) -> None:
    qworld.broker.down = True  # the broker is not needed for the 202
    job_id = qworld.start_job()

    assert qworld.job(job_id).status == "queued"
    rows = qworld.outbox()
    assert len(rows) == 1 and rows[0].published_at is None
    assert rows[0].task == TASK_RUN and str(rows[0].aggregate_id) == job_id
    assert json.loads(rows[0].payload) == {
        "tenant_id": str(qworld.world.tenant_id),
        "job_id": job_id,
    }
    assert qworld.broker.messages == []


def test_broker_outage_loses_nothing_the_periodic_relay_delivers(qworld: QueueWorld) -> None:
    qworld.broker.down = True
    job_id = qworld.start_job()
    qworld.broker.down = False

    assert qworld.app.tasks[TASK_RELAY].apply(throw=True).get() == 1  # the beat task
    assert qworld.deliver_all() == 1
    assert qworld.job(job_id).status == "succeeded"
    assert qworld.outbox()[0].published_at is not None


def test_healthy_broker_publishes_on_enqueue_without_waiting_for_beat(qworld: QueueWorld) -> None:
    job_id = qworld.start_job()
    assert len(qworld.broker.messages) == 1  # one best-effort relay round after the commit
    qworld.deliver_all()
    assert qworld.job(job_id).status == "succeeded"
    assert len(qworld.outbox()) == 1  # enqueue after the in-transaction row added no second row


def test_duplicate_delivery_runs_the_model_once(qworld: QueueWorld) -> None:
    job_id = qworld.start_job()
    message = qworld.broker.messages[0]
    qworld.run_task(message)
    qworld.run_task(message)  # redelivery after a late ack, or a relay retry
    qworld.run_task(message)

    assert len(qworld.world.router.sent) == 1
    with Session(qworld.engine) as session:
        assert len(session.scalars(select(SarDraft)).all()) == 1
    assert qworld.job(job_id).attempts == 1


def test_reaper_returns_an_expired_lease_to_queued_and_redelivers(qworld: QueueWorld) -> None:
    job_id = qworld.start_job()
    qworld.broker.messages.clear()  # the worker took the message, then died mid-job
    now = qworld.now[0]
    with Session(qworld.engine) as session:
        job = session.get(SarJob, __import__("uuid").UUID(job_id))
        job.status, job.attempts = "running", 1
        job.lease_expires_at = now + LEASE
        session.commit()

    assert qworld.app.tasks[TASK_REAP].apply(throw=True).get() == 0  # lease still valid
    qworld.now[0] = now + LEASE + timedelta(seconds=1)
    assert qworld.app.tasks[TASK_REAP].apply(throw=True).get() == 1

    assert qworld.job(job_id).status == "queued"
    assert len(qworld.broker.messages) == 1  # a new attempt: a new outbox row, relayed
    qworld.deliver_all()
    job = qworld.job(job_id)
    assert job.status == "succeeded" and job.attempts == 2


def test_reaper_fails_a_job_that_is_out_of_attempts(qworld: QueueWorld) -> None:
    job_id = qworld.start_job()
    qworld.broker.messages.clear()
    now = qworld.now[0]
    with Session(qworld.engine) as session:
        job = session.get(SarJob, __import__("uuid").UUID(job_id))
        job.status, job.attempts = "running", MAX_ATTEMPTS
        job.lease_expires_at = now - timedelta(seconds=1)
        session.commit()

    assert qworld.app.tasks[TASK_REAP].apply(throw=True).get() == 0
    job = qworld.job(job_id)
    assert job.status == "failed" and job.failure_code == "worker_lost"
    assert qworld.broker.messages == []


def test_reaper_redelivers_a_lost_message_for_a_job_left_queued(qworld: QueueWorld) -> None:
    job_id = qworld.start_job()
    qworld.broker.messages.clear()  # published, then lost in Redis
    assert qworld.outbox()[0].published_at is not None

    qworld.now[0] += timedelta(minutes=5)  # past the queued grace
    assert qworld.app.tasks[TASK_REAP].apply(throw=True).get() == 1
    assert len(qworld.broker.messages) == 1  # same attempt number: the row was reset and relayed
    assert len(qworld.outbox()) == 1
    qworld.deliver_all()
    assert qworld.job(job_id).status == "succeeded"


def test_enqueue_without_the_in_transaction_hook_writes_the_row_itself(
    qworld: QueueWorld,
) -> None:
    job_id = qworld.start_job()
    with Session(qworld.engine) as session:
        for row in qworld.outbox():
            session.delete(session.get(type(row), row.seq))
        session.commit()
    qworld.broker.messages.clear()

    qworld.queue.enqueue(qworld.world.tenant_id, __import__("uuid").UUID(job_id))
    assert len(qworld.broker.messages) == 1
    # A job that is not queued is not sent.
    qworld.deliver_all()
    qworld.queue.enqueue(qworld.world.tenant_id, __import__("uuid").UUID(job_id))
    assert len(qworld.broker.messages) == 0


def test_idempotency_key_returns_the_first_job_and_adds_no_second_message(
    qworld: QueueWorld,
) -> None:
    first = qworld.start_job(**{"Idempotency-Key": "key-1"})
    second = qworld.start_job(**{"Idempotency-Key": "key-1"})
    assert first == second
    assert len(qworld.outbox()) == 1
