"""Fixtures for the sign-in tests: real schema on SQLite, the real composition root, a fake IdP."""

# ruff: noqa: F811 (pytest fixtures are imported, then named as test arguments)
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.composition import compose
from app.core.session import SessionCodec
from app.core.settings import Settings
from app.main import create_app
from app.modules.audit.models import AuditEvent
from app.modules.identity.models import AppUser, RoleAssignment
from tests.identity.fakes import FakeOidc
from tests.persistence.conftest import Seed, seed, session, sqlite_engine  # noqa: F401

KEY = b"k" * 40
BASE = "https://app.test"
TENANT_SLUG = "tenant-alpha"


@dataclass
class Env:
    client: TestClient
    engine: Engine
    seed: Seed
    idp: FakeOidc
    codec: SessionCodec

    def grant(self, user: uuid.UUID, role: str) -> None:
        with Session(self.engine) as db:
            db.add(
                RoleAssignment(
                    id=uuid.uuid4(),
                    tenant_id=self.seed.tenant_id,
                    user_id=user,
                    role=role,
                    idp_group=f"grp-{role}",
                )
            )
            db.commit()

    def audit_types(self) -> list[str]:
        with Session(self.engine) as db:
            rows = db.scalars(
                select(AuditEvent)
                .where(AuditEvent.tenant_id == self.seed.tenant_id)
                .order_by(AuditEvent.sequence_no)
            ).all()
            return [row.event_type for row in rows]

    def roles_in_db(self, subject: str) -> list[str]:
        with Session(self.engine) as db:
            user = db.scalars(select(AppUser).where(AppUser.external_subject == subject)).first()
            if user is None:
                return []
            return sorted(
                db.scalars(
                    select(RoleAssignment.role).where(RoleAssignment.user_id == user.id)
                ).all()
            )

    def sign_in(self, subject: str, claims: dict[str, object] | None = None) -> str:
        """Run the whole flow and return the redirect target of the callback."""
        start = self.client.get("/api/v1/auth/login", params={"return_to": "/cases"})
        assert start.status_code == 302
        query = self.idp.approve(start.headers["location"], subject, claims)
        done = self.client.get("/api/v1/auth/callback", params=query)
        assert done.status_code == 302
        return done.headers["location"]

    def csrf(self) -> dict[str, str]:
        body = self.client.get("/api/v1/auth/session").json()
        return {"X-CSRF-Token": body["csrf_token"]}


def make_settings(tmp_path: Path, **overrides: object) -> Settings:
    key_file = tmp_path / "session.key"
    key_file.write_text(KEY.decode(), encoding="utf-8")
    values: dict[str, object] = {
        "environment": "test",
        "session_key_file": key_file,
        "public_base_url": BASE,
        "oidc_tenant_slug": TENANT_SLUG,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


def build_env(engine: Engine, seed_: Seed, settings: Settings, idp: FakeOidc | None = None) -> Env:
    fake = idp if idp is not None else FakeOidc()
    app = create_app(settings)
    compose(app, settings, engine=engine, oidc=fake)
    client = TestClient(app, base_url=BASE, raise_server_exceptions=False, follow_redirects=False)
    return Env(client, engine, seed_, fake, SessionCodec(KEY))


@pytest.fixture
def env(sqlite_engine: Engine, seed: Seed, tmp_path: Path) -> Iterator[Env]:
    environment = build_env(sqlite_engine, seed, make_settings(tmp_path))
    environment.grant(seed.author_id, "analyst")  # sub-analyst-001
    environment.grant(seed.approver_id, "compliance_officer")  # sub-officer-001
    yield environment
    environment.client.close()
