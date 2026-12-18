"""Worker process entrypoint (ADR-004).

    python -m app.worker worker    # consumes the drafting and maintenance queues
    python -m app.worker beat      # schedules the outbox relay and the lease reaper

Run one ``beat`` and any number of ``worker`` processes from the same backend image. The
worker needs a ``LedgerReader`` for drafting. The real reader (ingestion and detection) does
not exist yet, so ``build_worker_app`` takes it as an argument and ``main`` refuses to start
without one rather than guess a data source.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from datetime import UTC, datetime

from celery import Celery
from sqlalchemy.orm import Session, sessionmaker

from app.core.database import database_url, make_engine
from app.core.settings import Settings, SettingsError
from app.modules.audit.service import AuditWriter
from app.modules.sar.schemas.ports import GuidanceRetriever, LedgerReader, ModelGateway
from app.modules.sar.service.runtime import build_worker
from app.queue_wiring import build_celery_queue


def build_worker_app(
    settings: Settings,
    *,
    ledger: LedgerReader | None,
    model: ModelGateway,
    session_factory: Callable[[], Session] | None = None,
    guidance: GuidanceRetriever | None = None,
    app: Celery | None = None,
) -> Celery:
    if ledger is None:
        raise SettingsError("no ledger reader is configured; the drafting worker cannot start")
    if session_factory is None:
        session_factory = sessionmaker(make_engine(database_url(settings)), expire_on_commit=False)
    worker = build_worker(
        session_factory=session_factory,
        audit_factory=AuditWriter,
        ledger=ledger,
        model=model,
        guidance=guidance,
        clock=lambda: datetime.now(UTC),
    )
    return build_celery_queue(settings, session_factory, worker, app=app).app


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    role = args[0] if args else ""
    if role not in {"worker", "beat"}:
        sys.stderr.write("usage: python -m app.worker worker|beat\n")
        return 2
    settings = Settings()
    try:
        # The ledger reader and model client are wired here once those modules exist.
        from app.composition import _model_gateway

        celery_app = build_worker_app(settings, ledger=None, model=_model_gateway(settings))
    except SettingsError as exc:
        sys.stderr.write(f"worker not started: {exc}\n")
        return 1
    if role == "worker":
        celery_app.start(
            ["worker", "--loglevel=INFO", "-Q", "drafting,maintenance", "--concurrency=2"]
        )
    else:
        celery_app.start(["beat", "--loglevel=INFO", "-s", "/tmp/celerybeat-schedule"])  # noqa: S108
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
