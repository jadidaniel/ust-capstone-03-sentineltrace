"""Worker entrypoint: fails closed without a ledger reader; registers the tasks otherwise."""

from __future__ import annotations

import pytest
from celery import Celery
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.core.celery_app import make_celery
from app.core.settings import Settings, SettingsError
from app.modules.sar.service.worker import LEASE
from app.sar_celery import TASK_REAP, TASK_RELAY, TASK_RUN
from app.worker import build_worker_app, main
from tests.persistence.conftest import sqlite_engine  # noqa: F401
from tests.sar.conftest import FakeLedger, FakeRouter, make_ledger


def test_usage_error_returns_2() -> None:
    assert main([]) == 2
    assert main(["nonsense"]) == 2


def test_no_ledger_reader_refuses_to_start() -> None:
    settings = Settings(_env_file=None, environment="test")
    with pytest.raises(SettingsError):
        build_worker_app(settings, ledger=None, model=object())  # type: ignore[arg-type]


def test_build_worker_app_registers_tasks(sqlite_engine: Engine) -> None:  # noqa: F811
    settings = Settings(_env_file=None, environment="test")
    memory_app = make_celery(broker_url=None, lease_s=int(LEASE.total_seconds()))
    app = build_worker_app(
        settings,
        ledger=FakeLedger(make_ledger()),
        model=FakeRouter(),  # type: ignore[arg-type]
        session_factory=lambda: Session(sqlite_engine),
        app=memory_app,
    )
    assert isinstance(app, Celery)
    assert {TASK_RUN, TASK_RELAY, TASK_REAP} <= set(app.tasks)
