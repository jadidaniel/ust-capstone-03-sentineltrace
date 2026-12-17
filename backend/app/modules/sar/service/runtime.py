"""Composition helpers: build the SAR runtime (API side) and the drafting worker.

The composition root passes the ledger, case access, audit recorder factory, queue and
identity resolver. Nothing here chooses a queue technology (ADR-004 is not confirmed).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.modules.audit.schemas import AuditRecorder
from app.modules.sar.schemas.ports import (
    CaseAccess,
    DraftQueue,
    GuidanceRetriever,
    LedgerReader,
    ModelGateway,
    Principal,
    SarRuntime,
)
from app.modules.sar.service.worker import DraftingWorker
from app.modules.sar.service.workflow import SarService


def build_runtime(
    *,
    session_factory: Callable[[], Session],
    audit_factory: Callable[[Session], AuditRecorder],
    authenticate: Callable[[object], Principal | None],
    ledger: LedgerReader,
    case_access: CaseAccess,
    queue: DraftQueue,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    guidance: GuidanceRetriever | None = None,
) -> SarRuntime:
    def service_factory(session: Session) -> SarService:
        return SarService(
            session,
            audit=audit_factory(session),
            ledger=ledger,
            case_access=case_access,
            clock=clock,
            guidance=guidance,
        )

    return SarRuntime(
        session_factory=session_factory,
        authenticate=authenticate,
        service_factory=service_factory,
        queue=queue,
    )


def build_worker(
    *,
    session_factory: Callable[[], Session],
    audit_factory: Callable[[Session], AuditRecorder],
    ledger: LedgerReader,
    model: ModelGateway,
    retention_years: int = 5,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    guidance: GuidanceRetriever | None = None,
) -> DraftingWorker:
    return DraftingWorker(
        session_factory=session_factory,
        audit_factory=audit_factory,
        ledger=ledger,
        model=model,
        retention_years=retention_years,
        clock=clock,
        guidance=guidance,
    )
