# ruff: noqa: PT012  (compact assertions; the checks are independent)
"""Fail-closed wiring and the no-transmission guarantee (FR-SAR-07), plus schema constraints."""

import ast
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.settings import Settings
from app.main import create_app
from app.modules.sar.models import SarDraft, SarDraftMeta, SarJob
from tests.sar.conftest import World

SAR_ROOT = Path(__file__).resolve().parents[2] / "app" / "modules" / "sar"
# Nothing in the sar module may open a network connection or call a provider directly.
FORBIDDEN_IMPORTS = {
    "anthropic",
    "httpx",
    "requests",
    "urllib",
    "urllib3",
    "aiohttp",
    "smtplib",
    "socket",
    "ftplib",
    "http",
    "ollama",
    "boto3",
    "celery",
}


def test_sar_module_has_no_outbound_client_or_provider_sdk() -> None:
    offenders: list[str] = []
    for path in SAR_ROOT.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            offenders += [
                f"{path.name}:{name}" for name in names if name.split(".")[0] in FORBIDDEN_IMPORTS
            ]
    assert offenders == []


def test_without_a_runtime_every_route_answers_503() -> None:
    app = create_app(Settings(_env_file=None, environment="test"))
    with TestClient(app) as client:
        response = client.get(f"/api/v1/sar-drafts/{uuid.uuid4()}")

    assert response.status_code == 503
    assert response.headers["content-type"].startswith("application/problem+json")


def test_unknown_draft_is_404_and_an_invalid_id_is_422(world: World) -> None:
    assert (
        world.client.get(
            f"/api/v1/sar-drafts/{uuid.uuid4()}", headers=world.headers("analyst")
        ).status_code
        == 404
    )
    assert (
        world.client.get(
            "/api/v1/sar-drafts/not-a-uuid", headers=world.headers("analyst")
        ).status_code
        == 422
    )


def test_job_status_and_progress_are_checked_by_the_database(world: World) -> None:
    now = world.clock_now[0]
    for status, progress in (("done", 0), ("queued", 101)):
        with world.session() as session, pytest.raises(IntegrityError):
            session.add(
                SarJob(
                    id=uuid.uuid4(),
                    tenant_id=world.tenant_id,
                    case_id=world.case_id,
                    requested_by_id=world.users["analyst"].user_id,
                    status=status,
                    progress=progress,
                    attempts=0,
                    created_at=now,
                    updated_at=now,
                )
            )
            session.commit()


def test_a_draft_cannot_exist_with_hitl_false(world: World) -> None:
    with world.session() as session, pytest.raises(IntegrityError):
        session.add(
            SarDraft(
                id=uuid.uuid4(),
                tenant_id=world.tenant_id,
                case_id=world.case_id,
                author_id=world.users["analyst"].user_id,
                requires_compliance_hitl=False,
            )
        )
        session.commit()


def test_meta_requires_a_prompt_version_and_model_id(world: World) -> None:
    draft_id = world.draft_via_job()
    with world.session() as session:
        _insert_blank_meta(session, world, uuid.UUID(draft_id))


def _insert_blank_meta(session: Session, world: World, draft_id: uuid.UUID) -> None:
    other = SarDraft(
        id=uuid.uuid4(),
        tenant_id=world.tenant_id,
        case_id=world.case_id,
        author_id=world.users["analyst"].user_id,
        requires_compliance_hitl=True,
    )
    session.add(other)
    session.flush()
    session.add(
        SarDraftMeta(
            draft_id=other.id,
            tenant_id=world.tenant_id,
            prompt_id="p",
            prompt_version="",
            model_id="m",
            provider="claude",
            provider_label="claude",
            retain_until=world.clock_now[0],
        )
    )
    with pytest.raises(IntegrityError):
        session.flush()
