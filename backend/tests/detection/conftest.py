"""Fixtures for the detection tests: migrated SQLite, the real audit writer and detection API.

Only the edges are fake: the transaction source, the account scope and authentication.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.core.settings import Settings
from app.main import create_app
from app.modules.audit.models import AuditEvent
from app.modules.audit.repository import AuditEventRepository
from app.modules.audit.service import AuditWriter
from app.modules.detection.api import configure_detection
from app.modules.detection.schemas.ports import Principal
from app.modules.detection.service.facade import DetectionService, build_runtime
from app.modules.identity.models import AppUser, Tenant
from tests.detection.support import FakeScope
from tests.persistence.conftest import sqlite_engine  # noqa: F401

PEOPLE: dict[str, frozenset[str]] = {
    "analyst": frozenset({"analyst"}),
    "other_analyst": frozenset({"analyst"}),
    "senior": frozenset({"senior_investigator"}),
    "officer": frozenset({"compliance_officer"}),
    "admin1": frozenset({"admin"}),
    "admin2": frozenset({"admin"}),
    "auditor": frozenset({"auditor"}),
    "operator": frozenset({"platform_operator"}),
    "validator": frozenset({"model_risk_validator"}),
    "nobody": frozenset(),
}


@dataclass
class World:
    app: FastAPI
    client: TestClient
    engine: Engine
    scope: FakeScope
    tenant_id: uuid.UUID
    other_tenant_id: uuid.UUID
    users: dict[str, Principal]
    clock: list[datetime]

    def session(self) -> Session:
        return Session(self.engine)

    def service(self, session: Session) -> DetectionService:
        return DetectionService(
            session, audit=AuditWriter(session), scope=self.scope, clock=lambda: self.clock[0]
        )

    def headers(self, who: str) -> dict[str, str]:
        return {"X-Test-User": who}

    def audit_types(self) -> list[str]:
        with self.session() as session:
            rows: list[AuditEvent] = list(AuditEventRepository(session).list_chain(self.tenant_id))
            return [row.event_type for row in rows]


@pytest.fixture
def world(sqlite_engine: Engine) -> Iterator[World]:  # noqa: F811
    tenant = Tenant(id=uuid.uuid4(), slug="tenant-det")
    other = Tenant(id=uuid.uuid4(), slug="tenant-oth")
    users = {
        name: AppUser(id=uuid.uuid4(), tenant_id=tenant.id, external_subject=f"sub-{name}-001")
        for name in PEOPLE
    }
    tenant_id, other_id = tenant.id, other.id
    user_ids = {name: user.id for name, user in users.items()}
    with Session(sqlite_engine) as session:
        session.add_all([tenant, other])
        session.flush()
        session.add_all(users.values())
        session.commit()
    principals = {
        name: Principal(user_ids[name], tenant_id, roles) for name, roles in PEOPLE.items()
    }
    scope = FakeScope()
    clock = [datetime(2026, 12, 18, 9, 0, tzinfo=UTC)]

    def session_factory() -> Session:
        return Session(sqlite_engine, expire_on_commit=False)

    def authenticate(request: object) -> Principal | None:
        if not isinstance(request, Request):
            return None
        return principals.get(request.headers.get("X-Test-User", ""))

    app = create_app(Settings(_env_file=None, environment="test"))
    configure_detection(
        app,
        build_runtime(
            session_factory=session_factory,
            audit_factory=AuditWriter,
            authenticate=authenticate,
            scope=scope,
            clock=lambda: clock[0],
        ),
    )
    with TestClient(app) as client:
        yield World(app, client, sqlite_engine, scope, tenant_id, other_id, principals, clock)
