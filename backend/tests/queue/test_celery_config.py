"""Celery settings that ADR-004 depends on, and the queue choice by settings."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine

from app.composition import compose
from app.core.celery_app import QueueConfigError, make_celery
from app.core.settings import Settings, SettingsError
from app.modules.sar.service.queue import InProcessQueue
from app.modules.sar.service.worker import LEASE
from app.queue_wiring import build_celery_queue
from app.sar_celery import (
    TASK_REAP,
    TASK_RELAY,
    TASK_RUN,
    CeleryDraftQueue,
)
from tests.persistence.conftest import sqlite_engine  # noqa: F401
from tests.queue.conftest import QueueWorld
from tests.sar.conftest import FakeLedger, make_ledger

_MODEL: Any = object()


def _ledger() -> FakeLedger:
    return FakeLedger(make_ledger())


LEASE_S = int(LEASE.total_seconds())


def test_acks_late_and_visibility_timeout_exceed_the_lease() -> None:
    app = make_celery(broker_url=None, lease_s=LEASE_S)
    assert app.conf.task_acks_late is True
    assert app.conf.task_reject_on_worker_lost is True
    assert app.conf.worker_prefetch_multiplier == 1
    assert app.conf.broker_transport_options["visibility_timeout"] > LEASE_S
    assert app.conf.task_time_limit == LEASE_S
    assert app.conf.task_soft_time_limit < LEASE_S
    assert app.conf.accept_content == ["json"]


def test_a_visibility_timeout_not_longer_than_the_lease_is_refused() -> None:
    with pytest.raises(QueueConfigError):
        make_celery(broker_url=None, lease_s=LEASE_S, visibility_timeout_s=LEASE_S)


def test_tasks_and_beat_schedule_are_registered(qworld: QueueWorld) -> None:
    assert {TASK_RUN, TASK_RELAY, TASK_REAP} <= set(qworld.app.tasks)
    scheduled = {entry["task"] for entry in qworld.app.conf.beat_schedule.values()}
    assert scheduled == {TASK_RELAY, TASK_REAP}
    assert qworld.app.tasks[TASK_RUN].acks_late is True


def test_settings_default_keeps_the_in_process_queue(sqlite_engine: Engine) -> None:  # noqa: F811
    from fastapi import FastAPI

    settings = Settings(_env_file=None, environment="test")
    assert settings.queue_backend == "inprocess"
    composed = compose(
        FastAPI(),
        settings,
        engine=sqlite_engine,
        ledger=FakeLedger(make_ledger()),
        model=object(),  # type: ignore[arg-type]
    )
    assert isinstance(composed.queue, InProcessQueue)
    composed.queue.shutdown()


def test_celery_backend_without_redis_fails_closed(sqlite_engine: Engine) -> None:  # noqa: F811
    from fastapi import FastAPI

    settings = Settings(_env_file=None, environment="test", queue_backend="celery")
    with pytest.raises(SettingsError):
        compose(
            FastAPI(),
            settings,
            engine=sqlite_engine,
            ledger=FakeLedger(make_ledger()),
            model=object(),  # type: ignore[arg-type]
        )


def test_celery_backend_with_redis_url_builds_the_celery_queue(
    sqlite_engine: Engine,  # noqa: F811
) -> None:
    from fastapi import FastAPI

    settings = Settings(
        _env_file=None,
        environment="test",
        queue_backend="celery",
        redis_url="redis://redis:6379/0",
    )
    composed = compose(
        FastAPI(),
        settings,
        engine=sqlite_engine,
        ledger=FakeLedger(make_ledger()),
        model=object(),  # type: ignore[arg-type]
    )
    assert isinstance(composed.queue, CeleryDraftQueue)
    assert composed.sar_attached  # building the app makes no broker connection


def test_build_celery_queue_uses_settings_visibility_timeout(qworld: QueueWorld) -> None:
    settings = Settings(
        _env_file=None,
        environment="test",
        redis_url="redis://redis:6379/0",
        celery_visibility_timeout_s=7200,
    )
    stack = build_celery_queue(
        settings,
        lambda: None,
        qworld.worker,  # type: ignore[arg-type,return-value]
    )
    assert stack.app.conf.broker_transport_options["visibility_timeout"] == 7200
