"""Ingestion fixtures. The schema is the real Alembic schema on in-memory SQLite."""

# ruff: noqa: F811 (pytest fixtures are imported, then named as test arguments)
import uuid
from collections.abc import Callable
from dataclasses import dataclass

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.core.settings import Settings
from app.main import create_app
from app.modules.audit.service import AuditWriter
from app.modules.ingestion.schemas import Principal
from app.modules.ingestion.service import AccountTokenizer, IngestionFacade
from tests.persistence.conftest import Seed, seed, session, sqlite_engine  # noqa: F401

TOKEN_KEY = b"t" * 32


def make_facade(engine: Engine, *, tokenizer: AccountTokenizer | None = None) -> IngestionFacade:
    return IngestionFacade(
        session_factory=lambda: Session(engine),
        audit_factory=AuditWriter,
        tokenizer=tokenizer,
    )


def admin(seed_: Seed, roles: frozenset[str] = frozenset({"admin"})) -> Principal:
    return Principal(user_id=seed_.author_id, tenant_id=seed_.tenant_id, roles=roles)


@pytest.fixture
def tokenizer() -> AccountTokenizer:
    return AccountTokenizer(TOKEN_KEY)


@pytest.fixture
def facade(sqlite_engine: Engine, tokenizer: AccountTokenizer) -> IngestionFacade:
    return make_facade(sqlite_engine, tokenizer=tokenizer)


@dataclass
class Rig:
    client: TestClient
    engine: Engine
    seed: Seed

    def headers(self, role: str, tenant: uuid.UUID | None = None) -> dict[str, str]:
        return {
            "X-Role": role,
            "X-User": str(self.seed.author_id),
            "X-Tenant": str(tenant or self.seed.tenant_id),
        }


def _resolver(request: Request) -> Principal | None:
    role = request.headers.get("X-Role")
    user = request.headers.get("X-User")
    tenant = request.headers.get("X-Tenant")
    if not (role and user and tenant):
        return None
    return Principal(user_id=uuid.UUID(user), tenant_id=uuid.UUID(tenant), roles=frozenset({role}))


@pytest.fixture
def make_rig(sqlite_engine: Engine, seed: Seed, tokenizer: AccountTokenizer) -> Callable[..., Rig]:
    def build(*, with_tokenizer: bool = True) -> Rig:
        app = create_app(Settings(_env_file=None, environment="test"))
        app.state.ingestion_service = make_facade(
            sqlite_engine, tokenizer=tokenizer if with_tokenizer else None
        )
        app.state.ingestion_principal_resolver = _resolver
        return Rig(TestClient(app, raise_server_exceptions=False), sqlite_engine, seed)

    return build


@pytest.fixture
def rig(make_rig: Callable[..., Rig]) -> Rig:
    return make_rig()
