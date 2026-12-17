"""KYC test fixtures. The schema comes from the real Alembic revisions on in-memory SQLite."""

import uuid
from collections.abc import Callable
from dataclasses import dataclass

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.core.settings import Settings
from app.kyc_wiring import attach_kyc
from app.main import create_app
from app.modules.kyc.schemas import Principal
from tests.kyc.kyc_support import watchlist
from tests.persistence.conftest import Seed, seed, session, sqlite_engine  # noqa: F401

API = "/api/v1/kyc"


@dataclass
class Rig:
    client: TestClient
    app: FastAPI
    engine: Engine
    seed: Seed
    officer_two: uuid.UUID

    def headers(
        self, role: str, user: uuid.UUID | None = None, tenant: uuid.UUID | None = None
    ) -> dict[str, str]:
        user = user or {
            "analyst": self.seed.author_id,
            "compliance_officer": self.seed.approver_id,
        }.get(role, uuid.uuid4())
        return {"X-Role": role, "X-User": str(user), "X-Tenant": str(tenant or self.seed.tenant_id)}


def _resolver(request: Request) -> Principal | None:
    role = request.headers.get("X-Role")
    user = request.headers.get("X-User")
    tenant = request.headers.get("X-Tenant")
    if not (role and user and tenant):
        return None
    return Principal(user_id=uuid.UUID(user), tenant_id=uuid.UUID(tenant), role=role)


@pytest.fixture
def make_rig(sqlite_engine: Engine, seed: Seed) -> Callable[..., Rig]:  # noqa: F811
    def build(**attach_args: object) -> Rig:
        app = create_app(Settings(_env_file=None, environment="test"))
        attach_kyc(
            app,
            session_factory=lambda: Session(sqlite_engine),
            principal_resolver=_resolver,
            watchlist=attach_args.pop("watchlist", watchlist()),  # type: ignore[arg-type]
            **attach_args,  # type: ignore[arg-type]
        )
        return Rig(
            TestClient(app, raise_server_exceptions=False), app, sqlite_engine, seed, uuid.uuid4()
        )

    return build


@pytest.fixture
def rig(make_rig: Callable[..., Rig]) -> Rig:
    return make_rig()
