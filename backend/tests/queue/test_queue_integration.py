"""Redis and PostgreSQL integration checks. Skipped unless the test services are configured.

TEST_REDIS_URL: a disposable Redis (for example redis://localhost:6379/15).
TEST_DATABASE_URL: a disposable empty PostgreSQL database (as in tests/persistence).
No Docker was available when these were written, so they have not been run.
"""

from __future__ import annotations

import os
import threading
import uuid
from datetime import UTC, datetime

import pytest
from alembic import command
from sqlalchemy.orm import Session

from app.core.celery_app import make_celery
from app.core.database import make_engine
from app.core.outbox import OutboxRelay, add_outbox
from app.sar_celery import TASK_RUN, make_publisher
from tests.persistence.conftest import alembic_config

TEST_REDIS_URL = os.environ.get("TEST_REDIS_URL")
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")


@pytest.mark.redis
@pytest.mark.skipif(not TEST_REDIS_URL, reason="TEST_REDIS_URL is not set")
def test_message_round_trips_through_redis_with_the_visibility_timeout() -> None:
    from redis import Redis

    assert TEST_REDIS_URL is not None
    app = make_celery(broker_url=TEST_REDIS_URL, lease_s=600, visibility_timeout_s=3600)
    client = Redis.from_url(TEST_REDIS_URL)
    client.delete("drafting")
    publish = make_publisher(app)
    from app.core.outbox import OutboxMessage

    job = uuid.uuid4()
    publish(
        OutboxMessage(1, uuid.uuid4(), "sar_job", job, "drafting", TASK_RUN, {"job_id": str(job)})
    )
    assert client.llen("drafting") == 1
    with app.connection_for_read() as conn:
        assert conn.transport_options["visibility_timeout"] == 3600
    client.delete("drafting")


@pytest.mark.postgres
@pytest.mark.skipif(not TEST_DATABASE_URL, reason="TEST_DATABASE_URL is not set")
def test_two_relays_never_publish_the_same_row_twice_on_postgres() -> None:
    assert TEST_DATABASE_URL is not None
    engine = make_engine(TEST_DATABASE_URL)
    with engine.begin() as connection:
        command.upgrade(alembic_config(connection), "head")
    aggregates = [uuid.uuid4() for _ in range(20)]
    with Session(engine) as session:
        for agg in aggregates:
            add_outbox(
                session,
                tenant_id=uuid.uuid4(),
                aggregate_type="sar_job",
                aggregate_id=agg,
                queue="drafting",
                task=TASK_RUN,
                payload={"job_id": str(agg)},
                dedupe_key=f"test:{agg}",
                now=datetime.now(UTC),
            )
        session.commit()

    seen: list[uuid.UUID] = []
    lock = threading.Lock()

    def publish(message) -> None:  # noqa: ANN001
        with lock:
            seen.append(message.aggregate_id)

    def run() -> None:
        OutboxRelay(lambda: Session(engine), publish).relay_once()

    threads = [threading.Thread(target=run) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    mine = [a for a in seen if a in set(aggregates)]
    assert len(mine) == len(set(mine))
    engine.dispose()
