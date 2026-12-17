"""Fixtures for the SAR tests: real migrated SQLite, real audit writer, real guardrail pipeline.

Only the edges are fake: the ledger, case access, the queue and the model router. The model
router is a fake ``LLMRouter`` behind the real ``AiGatewayClient``, so the guardrails run on
every prompt and reply, and no network or provider SDK is touched.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.core.settings import Settings
from app.main import create_app
from app.modules.ai_gateway.guardrails.middleware import GatewayState
from app.modules.ai_gateway.router import ChatResult
from app.modules.audit.service import AuditWriter
from app.modules.cases.models import Alert, Case
from app.modules.identity.models import AppUser, Tenant
from app.modules.sar.api import configure_sar
from app.modules.sar.schemas.ports import (
    GuidanceRetriever,
    LedgerFinding,
    LedgerSnapshot,
    LedgerTransaction,
    Principal,
    SarRuntime,
)
from app.modules.sar.service.gateway import AiGatewayClient
from app.modules.sar.service.queue import FakeQueue
from app.modules.sar.service.runtime import build_runtime, build_worker
from tests.persistence.conftest import sqlite_engine  # noqa: F401

GOOD_NARRATIVE = (
    "Who: The holder of the reviewed account.\n"
    "What: Three cash deposits just under the $10,000.00 reporting threshold "
    "(T001, T002, T003), of $9,800.00, $9,800.00 and $9,700.50.\n"
    "When: Between 2026-11-02 and 2026-11-04.\n"
    "Where: Branch channel deposits (T001).\n"
    "Why: The pattern is consistent with structuring (T002, T003)."
)


def make_ledger() -> LedgerSnapshot:
    txns = (
        LedgerTransaction(
            "T001",
            "2026-11-02",
            "DEPOSIT",
            Decimal("9800.00"),
            "BRANCH",
            "Cash deposit",
            "Cash deposit",
        ),
        LedgerTransaction(
            "T002",
            "2026-11-03",
            "DEPOSIT",
            Decimal("9800.00"),
            "BRANCH",
            "Cash deposit",
            "Cash deposit",
        ),
        LedgerTransaction(
            "T003",
            "2026-11-04",
            "DEPOSIT",
            Decimal("9700.50"),
            "BRANCH",
            "Cash deposit",
            "Cash deposit",
        ),
    )
    finding = LedgerFinding(
        "structuring",
        "high",
        ("T001", "T002", "T003"),
        ("2026-11-02", "2026-11-03", "2026-11-04"),
        "Three deposits just under the reporting threshold in three days",
    )
    return LedgerSnapshot(txns, (finding,))


class FakeLedger:
    def __init__(self, snapshot: LedgerSnapshot) -> None:
        self.snapshot = snapshot

    def load(self, tenant_id: uuid.UUID, case_id: uuid.UUID) -> LedgerSnapshot:
        return self.snapshot


class FakeCaseAccess:
    def __init__(self) -> None:
        self.denied_users: set[uuid.UUID] = set()

    def can_access(self, principal: Principal, case_id: uuid.UUID) -> bool:
        return principal.user_id not in self.denied_users


class FakeRouter:
    """Stands in for ``LLMRouter``: scripted replies, records every prompt it was sent."""

    claude_model = "claude-sonnet-5-gama"

    def __init__(self) -> None:
        self.script: list[str | Exception] = [GOOD_NARRATIVE]
        self.sent: list[str] = []
        self.provider, self.provider_label, self.model = "claude", "claude", "claude-sonnet-5-gama"

    def chat(self, messages, system=None, max_tokens=1024):  # noqa: ANN001, ANN201
        self.sent.append(messages[0]["content"])
        item = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if isinstance(item, Exception):
            raise item
        return ChatResult(
            item, self.provider, self.model, self.provider != "claude", None, self.provider_label
        )


@dataclass
class World:
    app: FastAPI
    client: TestClient
    engine: Engine
    queue: FakeQueue
    router: FakeRouter
    ledger: FakeLedger
    access: FakeCaseAccess
    runtime: SarRuntime
    tenant_id: uuid.UUID
    case_id: uuid.UUID
    users: dict[str, Principal]
    clock_now: list[datetime] = field(default_factory=list)

    def headers(self, who: str, **extra: str) -> dict[str, str]:
        return {"X-Test-User": who, **extra}

    def session(self) -> Session:
        return Session(self.engine)

    def draft_via_job(self, who: str = "analyst") -> str:
        """Request a draft, run the worker, return the draft ID."""
        response = self.client.post(
            f"/api/v1/cases/{self.case_id}/sar-drafts", headers=self.headers(who)
        )
        assert response.status_code == 202, response.text
        self.queue.run_all()
        job = self.client.get(response.headers["Location"], headers=self.headers(who)).json()
        assert job["status"] == "succeeded", job
        return job["draft_id"]

    def edit(self, draft_id: str, who: str, narrative: str, etag: str | None):  # noqa: ANN201
        headers = self.headers(who, **({"If-Match": etag} if etag else {}))
        return self.client.post(
            f"/api/v1/sar-drafts/{draft_id}/versions",
            json={"narrative": narrative},
            headers=headers,
        )


@pytest.fixture
def world(sqlite_engine: Engine, tmp_path: Path) -> Iterator[World]:  # noqa: F811
    with make_world(sqlite_engine, tmp_path) as built:
        yield built


@pytest.fixture
def guided_world(sqlite_engine: Engine, tmp_path: Path) -> Callable[..., object]:  # noqa: F811
    """Build a world with a guidance retriever: ``with guided_world(retriever) as world:``."""
    return lambda guidance: make_world(sqlite_engine, tmp_path, guidance)


@contextmanager
def make_world(
    sqlite_engine: Engine,  # noqa: F811
    tmp_path: Path,
    guidance: GuidanceRetriever | None = None,
) -> Iterator[World]:
    tenant = Tenant(id=uuid.uuid4(), slug="tenant-sar")
    people = {
        name: AppUser(id=uuid.uuid4(), tenant_id=tenant.id, external_subject=f"sub-{name}-001")
        for name in ("analyst", "outsider", "officer1", "officer2")
    }
    account_id = uuid.uuid4()
    alert = Alert(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        account_id=account_id,
        rule_version_id=uuid.uuid4(),
        observed_at=datetime(2026, 11, 5, tzinfo=UTC),
    )
    case = Case(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        alert_id=alert.id,
        account_id=account_id,
        state="Drafting",
        version=1,
    )
    ids = {name: person.id for name, person in people.items()}
    tenant_id, case_id = tenant.id, case.id
    with Session(sqlite_engine) as s:
        s.add(tenant)
        s.flush()
        s.add_all([*people.values(), alert])
        s.flush()
        s.add(case)
        s.commit()

    principals = {
        "analyst": Principal(ids["analyst"], tenant_id, frozenset({"analyst"})),
        "outsider": Principal(ids["outsider"], tenant_id, frozenset({"analyst"})),
        "officer1": Principal(ids["officer1"], tenant_id, frozenset({"compliance_officer"})),
        "officer2": Principal(ids["officer2"], tenant_id, frozenset({"compliance_officer"})),
    }

    def authenticate(request: object) -> Principal | None:
        assert isinstance(request, Request)
        return principals.get(request.headers.get("X-Test-User", ""))

    ledger, access, queue, router = (
        FakeLedger(make_ledger()),
        FakeCaseAccess(),
        FakeQueue(),
        FakeRouter(),
    )
    access.denied_users.add(principals["outsider"].user_id)
    gateway = AiGatewayClient(router, GatewayState(audit_path=tmp_path / "gateway-audit.jsonl"))  # type: ignore[arg-type]
    clock_now = [datetime.now(UTC)]
    clock: Callable[[], datetime] = lambda: clock_now[0]  # noqa: E731

    def session_factory() -> Session:
        return Session(sqlite_engine)

    def audit_factory(session: Session) -> AuditWriter:
        return AuditWriter(session)

    runtime = build_runtime(
        session_factory=session_factory,
        audit_factory=audit_factory,
        authenticate=authenticate,
        ledger=ledger,
        case_access=access,
        queue=queue,
        clock=clock,
        guidance=guidance,
    )
    worker = build_worker(
        session_factory=session_factory,
        audit_factory=audit_factory,
        ledger=ledger,
        model=gateway,
        clock=clock,
        guidance=guidance,
    )
    queue.bind(worker.run)

    app = create_app(Settings(_env_file=None, environment="test"))
    configure_sar(app, runtime)
    with TestClient(app) as client:
        yield World(
            app,
            client,
            sqlite_engine,
            queue,
            router,
            ledger,
            access,
            runtime,
            tenant_id,
            case_id,
            principals,
            clock_now,
        )
