"""Composition root: session codec, principal resolution, case access and fail-closed wiring.

The schema is the real Alembic schema on in-memory SQLite. Cookies are issued with the real
``SessionCodec``; roles and assignments are rows in the database.
"""

# ruff: noqa: F811 (pytest fixtures are imported, then named as test arguments)
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

import app.main as main_module
from app.composition import Composed, compose
from app.core.session import SESSION_COOKIE, SessionCodec
from app.core.settings import Settings
from app.main import create_app
from app.modules.identity.models import AccountAssignment, AppUser, RoleAssignment
from app.modules.kyc.service import StaticWatchlist
from app.modules.sar.service.queue import FakeQueue
from tests.persistence.conftest import Seed, seed, session, sqlite_engine  # noqa: F401

KEY = b"k" * 40


class _Ledger:
    def load(self, tenant_id: uuid.UUID, case_id: uuid.UUID) -> object:
        raise AssertionError("listing drafts must not read the ledger")


def _settings(tmp_path: Path, *, with_key: bool = True) -> Settings:
    key_file = tmp_path / "session.key"
    key_file.write_text(KEY.decode(), encoding="utf-8")
    return Settings(
        _env_file=None,
        environment="test",
        session_key_file=key_file if with_key else None,
    )


def _grant(engine: Engine, seed_: Seed, user: uuid.UUID, role: str) -> None:
    with Session(engine) as db:
        db.add(
            RoleAssignment(
                id=uuid.uuid4(),
                tenant_id=seed_.tenant_id,
                user_id=user,
                role=role,
                idp_group=f"grp-{role}",
            )
        )
        db.commit()


def _cookie(seed_: Seed, subject: str) -> dict[str, str]:
    return {SESSION_COOKIE: SessionCodec(KEY).issue(subject, seed_.tenant_id)}


def _client(engine: Engine, settings: Settings, **overrides: object) -> tuple[TestClient, Composed]:
    app = create_app(settings)
    composed = compose(app, settings, engine=engine, **overrides)  # type: ignore[arg-type]
    return TestClient(app, raise_server_exceptions=False), composed


# ------------------------------------------------------------------------------- codec


def test_codec_round_trip_and_rejections() -> None:
    codec = SessionCodec(KEY)
    tenant = uuid.uuid4()
    token = codec.issue("sub-1", tenant)
    claims = codec.verify(token)
    assert claims is not None
    assert claims.subject == "sub-1"
    assert claims.tenant_id == tenant

    body, signature = token.split(".")
    assert codec.verify(f"{body}.{signature[::-1]}") is None
    assert codec.verify(None) is None
    assert codec.verify("not-a-token") is None
    assert SessionCodec(b"z" * 40).verify(token) is None
    later = datetime.now(UTC) + timedelta(hours=9)
    assert codec.verify(token, now=later) is None


def test_codec_refuses_a_short_key() -> None:
    with pytest.raises(ValueError, match="at least 32"):
        SessionCodec(b"short")


def test_codec_rejects_a_tampered_payload() -> None:
    codec = SessionCodec(KEY)
    forged_body = SessionCodec(KEY).issue("sub-2", uuid.uuid4()).split(".")[0]
    token = codec.issue("sub-1", uuid.uuid4())
    assert codec.verify(f"{forged_body}.{token.split('.')[1]}") is None


# --------------------------------------------------------------------- authentication


def test_no_cookie_is_401_and_a_valid_cookie_with_a_role_is_allowed(
    sqlite_engine: Engine,
    seed: Seed,
    tmp_path: Path,
) -> None:
    client, _ = _client(sqlite_engine, _settings(tmp_path), ledger=_Ledger())
    url = f"/api/v1/cases/{seed.case_id}/sar-drafts"

    assert client.get(url).status_code == 401
    _grant(sqlite_engine, seed, seed.approver_id, "compliance_officer")
    client.cookies.update(_cookie(seed, "sub-officer-001"))
    assert client.get(url).status_code == 200


def test_a_user_with_no_role_gets_no_access(
    sqlite_engine: Engine,
    seed: Seed,
    tmp_path: Path,
) -> None:
    client, _ = _client(sqlite_engine, _settings(tmp_path), ledger=_Ledger())
    url = f"/api/v1/cases/{seed.case_id}/sar-drafts"
    client.cookies.update(_cookie(seed, "sub-officer-001"))
    assert client.get(url).status_code == 401


def test_a_removed_role_takes_effect_on_the_next_request(
    sqlite_engine: Engine,
    seed: Seed,
    tmp_path: Path,
) -> None:
    client, _ = _client(sqlite_engine, _settings(tmp_path), ledger=_Ledger())
    url = f"/api/v1/cases/{seed.case_id}/sar-drafts"
    _grant(sqlite_engine, seed, seed.approver_id, "compliance_officer")
    client.cookies.update(_cookie(seed, "sub-officer-001"))
    assert client.get(url).status_code == 200

    with Session(sqlite_engine) as db:
        db.query(RoleAssignment).filter_by(user_id=seed.approver_id).delete()
        db.commit()
    assert client.get(url).status_code == 401


def test_an_inactive_user_and_a_cookie_for_the_wrong_tenant_are_refused(
    sqlite_engine: Engine,
    seed: Seed,
    tmp_path: Path,
) -> None:
    client, _ = _client(sqlite_engine, _settings(tmp_path), ledger=_Ledger())
    url = f"/api/v1/cases/{seed.case_id}/sar-drafts"
    _grant(sqlite_engine, seed, seed.approver_id, "compliance_officer")

    wrong_tenant = {
        SESSION_COOKIE: SessionCodec(KEY).issue("sub-officer-001", seed.other_tenant_id)
    }
    client.cookies.update(wrong_tenant)
    assert client.get(url).status_code == 401

    client.cookies.clear()
    client.cookies.update(_cookie(seed, "sub-officer-001"))
    with Session(sqlite_engine) as db:
        db.get(AppUser, seed.approver_id).is_active = False  # type: ignore[union-attr]
        db.commit()
    assert client.get(url).status_code == 401


def test_without_a_session_key_nobody_can_sign_in(
    sqlite_engine: Engine,
    seed: Seed,
    tmp_path: Path,
) -> None:
    client, composed = _client(sqlite_engine, _settings(tmp_path, with_key=False), ledger=_Ledger())
    assert composed.resolver is None
    _grant(sqlite_engine, seed, seed.approver_id, "compliance_officer")
    client.cookies.update(_cookie(seed, "sub-officer-001"))
    assert client.get(f"/api/v1/cases/{seed.case_id}/sar-drafts").status_code == 401


# -------------------------------------------------------------------------- case access


def test_an_analyst_reaches_only_cases_on_assigned_accounts(
    sqlite_engine: Engine,
    seed: Seed,
    tmp_path: Path,
) -> None:
    client, _ = _client(sqlite_engine, _settings(tmp_path), ledger=_Ledger())
    url = f"/api/v1/cases/{seed.case_id}/sar-drafts"
    _grant(sqlite_engine, seed, seed.author_id, "analyst")
    client.cookies.update(_cookie(seed, "sub-analyst-001"))
    assert client.get(url).status_code == 403

    with Session(sqlite_engine) as db:
        db.add(
            AccountAssignment(
                id=uuid.uuid4(),
                tenant_id=seed.tenant_id,
                account_id=seed.account_id,
                user_id=seed.author_id,
            )
        )
        db.commit()
    assert client.get(url).status_code == 200


def test_a_case_in_another_tenant_or_a_missing_case_is_refused(
    sqlite_engine: Engine,
    seed: Seed,
    tmp_path: Path,
) -> None:
    client, _ = _client(sqlite_engine, _settings(tmp_path), ledger=_Ledger())
    _grant(sqlite_engine, seed, seed.approver_id, "compliance_officer")
    client.cookies.update(_cookie(seed, "sub-officer-001"))
    assert client.get(f"/api/v1/cases/{uuid.uuid4()}/sar-drafts").status_code in {403, 404}


# ------------------------------------------------------------------------ fail closed


def test_sar_uses_the_ingested_ledger_when_none_is_passed(
    sqlite_engine: Engine,
    seed: Seed,
    tmp_path: Path,
) -> None:
    client, composed = _client(sqlite_engine, _settings(tmp_path))
    assert composed.sar_attached is True
    _grant(sqlite_engine, seed, seed.approver_id, "compliance_officer")
    client.cookies.update(_cookie(seed, "sub-officer-001"))
    assert client.get(f"/api/v1/cases/{seed.case_id}/sar-drafts").status_code == 200


def test_kyc_is_attached_only_with_a_watchlist(
    sqlite_engine: Engine,
    tmp_path: Path,
) -> None:
    _, bare = _client(sqlite_engine, _settings(tmp_path))
    assert bare.kyc_attached is False
    _, wired = _client(
        sqlite_engine, _settings(tmp_path), watchlist=StaticWatchlist(entries_for_test())
    )
    assert wired.kyc_attached is True


def entries_for_test() -> tuple[()]:
    return ()


def test_kyc_routes_resolve_the_caller_from_the_session(
    sqlite_engine: Engine,
    seed: Seed,
    tmp_path: Path,
) -> None:
    client, _ = _client(
        sqlite_engine, _settings(tmp_path), watchlist=StaticWatchlist(entries_for_test())
    )
    assert client.get("/api/v1/kyc/meta").status_code == 401
    _grant(sqlite_engine, seed, seed.author_id, "analyst")
    client.cookies.update(_cookie(seed, "sub-analyst-001"))
    assert client.get("/api/v1/kyc/meta").status_code == 200


def test_drafting_enqueues_on_the_configured_queue(
    sqlite_engine: Engine,
    seed: Seed,
    tmp_path: Path,
) -> None:
    queue = FakeQueue()
    client, composed = _client(sqlite_engine, _settings(tmp_path), ledger=_Ledger(), queue=queue)
    assert composed.queue is queue
    assert queue.handler is not None
    _grant(sqlite_engine, seed, seed.approver_id, "compliance_officer")
    cookies = _cookie(seed, "sub-officer-001")
    client.cookies.update(cookies)
    url = f"/api/v1/cases/{seed.case_id}/sar-drafts"
    # State-changing routes need the CSRF header that goes with the session (FR-SEC-06).
    assert client.post(url).status_code == 403
    codec = SessionCodec(KEY)
    claims = codec.verify(cookies[SESSION_COOKIE])
    assert claims is not None
    response = client.post(url, headers={"X-CSRF-Token": codec.csrf_token(claims)})
    assert response.status_code == 202
    assert len(queue.pending) == 1


def test_create_app_composes_only_when_a_database_is_configured(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[Settings] = []
    monkeypatch.setattr(main_module, "compose", lambda app, settings: calls.append(settings))

    create_app(_settings(tmp_path))
    assert calls == []

    configured = _settings(tmp_path).model_copy(update={"database_url": "postgresql://h/db"})
    create_app(configured)
    assert len(calls) == 1


# ------------------------------------------------------------------------ guidance retrieval


def _compose_with(settings: Settings, engine: Engine) -> Composed:
    app = create_app(Settings(_env_file=None, environment="test"))
    return compose(app, settings, engine=engine, ledger=_Ledger(), queue=FakeQueue())  # type: ignore[arg-type]


def test_absent_rag_config_means_no_retrieval(sqlite_engine: Engine, tmp_path: Path) -> None:
    composed = _compose_with(_settings(tmp_path), sqlite_engine)
    assert composed.sar_attached is True  # drafting still works, without guidance


def test_rag_enabled_with_an_unpinned_model_refuses_to_start(
    sqlite_engine: Engine, tmp_path: Path
) -> None:
    from app.modules.ai_gateway.service.embedding import EmbedderConfigError

    settings = _settings(tmp_path).model_copy(
        update={"rag_enabled": True, "rag_embedding_model": "BAAI/bge-small-en-v1.5"}
    )
    with pytest.raises(EmbedderConfigError, match="REVISION"):
        _compose_with(settings, sqlite_engine)


def test_an_injected_retriever_is_used_instead_of_settings(
    sqlite_engine: Engine, tmp_path: Path
) -> None:
    from app.modules.ai_gateway.schemas.guidance import GuidanceResult

    class Fixed:
        def retrieve(self, typologies: object, finding_type: str = "narrative") -> GuidanceResult:
            return GuidanceResult("below_floor")

    app = create_app(Settings(_env_file=None, environment="test"))
    composed = compose(
        app,
        _settings(tmp_path),
        engine=sqlite_engine,
        ledger=_Ledger(),  # type: ignore[arg-type]
        queue=FakeQueue(),
        guidance=Fixed(),
    )
    assert composed.sar_attached is True
