"""Composition root: builds the real dependencies and attaches the KYC and SAR modules.

It lives outside ``app/modules`` so the layer rules hold: this is the one place that may see
every module's repository and the settings. ``compose`` is called by ``create_app`` when a
database is configured. Each part fails closed:

- No ``SESSION_KEY_FILE``: no caller can be authenticated, so routes answer 401.
- Ledger reader: ``compose`` builds the real one over the ingested tables (S1.1) unless a test
  passes its own. Verified findings come from detection through ``findings``; with none, a
  drafting job stops with ``no_findings`` instead of inventing any.
- Ingestion routes need the same session. Without ``TOKENIZATION_KEY_FILE`` a card or IBAN
  account identifier is quarantined (never stored); ledger references (``ACC-<digits>``) load.
- No watchlist file: KYC is not attached and its routes answer 503.

Roles are read from the database on every request, never from the cookie or a header.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi import FastAPI, Request
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.database import database_url, make_engine
from app.core.session import SESSION_COOKIE, SessionCodec
from app.core.settings import Settings, SettingsError
from app.detection_wiring import DetectionFindingsSource
from app.identity_wiring import attach_identity
from app.kyc_wiring import attach_kyc
from app.modules.ai_gateway.router import LLMRouter
from app.modules.ai_gateway.service.embedding import SentenceTransformerEmbedder, require_pin
from app.modules.ai_gateway.service.guidance import GuidanceService
from app.modules.audit.service import AuditWriter
from app.modules.cases.repository import CaseRepository
from app.modules.cases.schemas import CasePrincipal
from app.modules.cases.service.access import can_reach
from app.modules.cases.service.sar_port import CaseSarStatePort
from app.modules.detection.api import configure_detection
from app.modules.detection.schemas.ports import AccountScope
from app.modules.detection.schemas.ports import Principal as DetectionPrincipal
from app.modules.detection.service.facade import build_runtime as build_detection_runtime
from app.modules.identity.models import ROLE_VALUES, AppUser
from app.modules.identity.repository import IdentityRepository
from app.modules.identity.schemas import OidcClient
from app.modules.ingestion.schemas import Principal as IngestionPrincipal
from app.modules.ingestion.service import (
    AccountTokenizer,
    FindingsSource,
    IngestedLedgerReader,
    IngestionFacade,
)
from app.modules.kyc.schemas import Principal as KycPrincipal
from app.modules.kyc.service import StaticWatchlist
from app.modules.kyc.service.screening import load_watchlist
from app.modules.sar.api import configure_sar
from app.modules.sar.schemas.ports import (
    CaseAccess,
    DraftQueue,
    GuidanceRetriever,
    LedgerReader,
    ModelGateway,
)
from app.modules.sar.schemas.ports import Principal as SarPrincipal
from app.modules.sar.service.gateway import AiGatewayClient
from app.modules.sar.service.queue import InProcessQueue
from app.modules.sar.service.runtime import build_runtime, build_worker
from app.queue_wiring import build_celery_queue

log = logging.getLogger(__name__)

# One role for modules that take a single role (KYC): the most privileged one the user holds.
_PRECEDENCE: tuple[str, ...] = (
    "compliance_officer",
    "senior_investigator",
    "analyst",
    "admin",
    "auditor",
    "platform_operator",
    "model_risk_validator",
)


@dataclass(frozen=True)
class Caller:
    user_id: uuid.UUID
    tenant_id: uuid.UUID
    roles: frozenset[str]


class SessionResolver:
    """Request to ``Caller``: verify the cookie, then read the user and roles from the database."""

    def __init__(self, session_factory: Callable[[], Session], codec: SessionCodec) -> None:
        self._session_factory = session_factory
        self._codec = codec

    def resolve(self, request: Request) -> Caller | None:
        claims = self._codec.verify(request.cookies.get(SESSION_COOKIE))
        if claims is None:
            return None
        with self._session_factory() as session:
            user = session.scalars(
                select(AppUser).where(
                    AppUser.tenant_id == claims.tenant_id,
                    AppUser.external_subject == claims.subject,
                )
            ).first()
            if user is None or not user.is_active:
                return None
            stored = IdentityRepository(session).roles_for_user(claims.tenant_id, user.id)
            user_id, tenant_id = user.id, claims.tenant_id
        # An unknown role string grants nothing (FR-SEC-02). No known role means no access.
        roles = frozenset(role for role in stored if role in ROLE_VALUES)
        if not roles:
            return None
        return Caller(user_id=user_id, tenant_id=tenant_id, roles=roles)

    def sar_principal(self, request: object) -> SarPrincipal | None:
        if not isinstance(request, Request):
            return None
        caller = self.resolve(request)
        if caller is None:
            return None
        return SarPrincipal(user_id=caller.user_id, tenant_id=caller.tenant_id, roles=caller.roles)

    def ingestion_principal(self, request: Request) -> IngestionPrincipal | None:
        caller = self.resolve(request)
        if caller is None:
            return None
        return IngestionPrincipal(
            user_id=caller.user_id, tenant_id=caller.tenant_id, roles=caller.roles
        )

    def detection_principal(self, request: object) -> DetectionPrincipal | None:
        if not isinstance(request, Request):
            return None
        caller = self.resolve(request)
        if caller is None:
            return None
        return DetectionPrincipal(
            user_id=caller.user_id, tenant_id=caller.tenant_id, roles=caller.roles
        )

    def kyc_principal(self, request: Request) -> KycPrincipal | None:
        caller = self.resolve(request)
        if caller is None:
            return None
        role = next(r for r in _PRECEDENCE if r in caller.roles)
        return KycPrincipal(user_id=caller.user_id, tenant_id=caller.tenant_id, role=role)


class IdentityDirectory:
    """The cases module's ``AccessDirectory``, answered by identity (FR-CASE-03)."""

    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self._session_factory = session_factory

    def visible_accounts(self, tenant_id: uuid.UUID, user_id: uuid.UUID) -> set[uuid.UUID]:
        with self._session_factory() as session:
            return IdentityRepository(session).accounts_visible_to(tenant_id, user_id)

    def roles(self, tenant_id: uuid.UUID, user_id: uuid.UUID) -> frozenset[str]:
        with self._session_factory() as session:
            user = session.scalars(
                select(AppUser).where(AppUser.tenant_id == tenant_id, AppUser.id == user_id)
            ).first()
            if user is None or not user.is_active:
                return frozenset()
            stored = IdentityRepository(session).roles_for_user(tenant_id, user_id)
            return frozenset(role for role in stored if role in ROLE_VALUES)


class DbCaseAccess:
    """A user reaches a case through an assigned account (FR-CASE-03).

    The rule lives in the cases module (``can_reach``): the case must exist in the caller's
    tenant, a Compliance Officer reaches every case in it, and everyone else needs the case's
    account among the accounts assigned to them directly or through a team.
    """

    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self._session_factory = session_factory
        self._directory = IdentityDirectory(session_factory)

    def can_access(self, principal: SarPrincipal, case_id: uuid.UUID) -> bool:
        with self._session_factory() as session:
            case = CaseRepository(session).get_case(principal.tenant_id, case_id)
            if case is None:
                return False
            who = CasePrincipal(principal.user_id, principal.tenant_id, principal.roles)
            return can_reach(who, case, self._directory)


class DbCaseAccountLookup:
    """The ingested account behind a case, for the ledger reader (tenant-scoped)."""

    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self._session_factory = session_factory

    def account_for_case(self, tenant_id: uuid.UUID, case_id: uuid.UUID) -> uuid.UUID | None:
        return self._lookup(tenant_id, case_id)

    def _lookup(self, tenant_id: uuid.UUID, case_id: uuid.UUID) -> uuid.UUID | None:
        with self._session_factory() as session:
            case = CaseRepository(session).get_case(tenant_id, case_id)
            return case.account_id if case is not None else None


class DbAccountScope:
    """Accounts a user may see: assigned directly or through a team (FR-CASE-03)."""

    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self._session_factory = session_factory

    def visible_accounts(self, tenant_id: uuid.UUID, user_id: uuid.UUID) -> frozenset[uuid.UUID]:
        with self._session_factory() as session:
            return frozenset(IdentityRepository(session).accounts_visible_to(tenant_id, user_id))


@dataclass
class Composed:
    """What ``compose`` built, kept on ``app.state.composed`` so shutdown and tests can reach it."""

    engine: Engine
    session_factory: Callable[[], Session]
    resolver: SessionResolver | None
    queue: DraftQueue | None
    kyc_attached: bool
    sar_attached: bool
    # The port sar uses to move a case state (S1.3); sar takes it as ``CaseStatePort``.
    case_state_port: CaseSarStatePort | None = None


def _session_codec(settings: Settings) -> SessionCodec | None:
    try:
        key = settings.secret("session_key").get_secret_value().encode("utf-8")
    except SettingsError:
        return None
    return SessionCodec(key, idle_timeout=timedelta(minutes=settings.session_idle_minutes))


def _tokenizer(settings: Settings) -> AccountTokenizer | None:
    try:
        key = settings.secret("tokenization_key").get_secret_value().encode("utf-8")
        return AccountTokenizer(key)
    except (SettingsError, ValueError):
        log.warning("no usable tokenization key: card and IBAN identifiers will be quarantined")
        return None


def _watchlist(path: Path | None) -> StaticWatchlist | None:
    if path is None or not path.is_file():
        return None
    return StaticWatchlist(tuple(load_watchlist(path)), list_version=path.name)


def _model_gateway(settings: Settings) -> ModelGateway:
    """Claude first, Ollama as fallback, through the ai_gateway router and guardrails only.

    The router makes no network call until the first request.
    """
    breaker = None
    url = settings.redis_url_value()
    if url is not None:
        from redis import Redis

        from app.modules.ai_gateway.breaker import RedisCircuitBreaker

        breaker = RedisCircuitBreaker(
            Redis.from_url(url.get_secret_value()),
            failure_threshold=settings.breaker_failure_threshold,
            cooldown_s=settings.breaker_cooldown_s,
        )
    return AiGatewayClient(LLMRouter(breaker=breaker))


def _guidance(settings: Settings, factory: Callable[[], Session]) -> GuidanceRetriever | None:
    """Real retriever when RAG_ENABLED. Unset means no retrieval; an unpinned model refuses."""
    if not settings.rag_enabled:
        return None
    pin = require_pin(
        settings.rag_embedding_model,
        settings.rag_embedding_revision,
        settings.rag_embedding_digest,
        settings.rag_model_dir,
    )
    return GuidanceService(
        factory,
        SentenceTransformerEmbedder(pin),
        top_k=settings.rag_top_k,
        similarity_floor=settings.rag_similarity_floor,
    )


def compose(
    app: FastAPI,
    settings: Settings,
    *,
    engine: Engine | None = None,
    ledger: LedgerReader | None = None,
    model: ModelGateway | None = None,
    queue: DraftQueue | None = None,
    case_access: CaseAccess | None = None,
    watchlist: StaticWatchlist | None = None,
    guidance: GuidanceRetriever | None = None,
    oidc: OidcClient | None = None,
    findings: FindingsSource | None = None,
    account_scope: AccountScope | None = None,
) -> Composed:
    """Attach KYC and SAR to ``app``. Any argument overrides the default (tests, later modules)."""
    engine = engine if engine is not None else make_engine(database_url(settings))
    factory: Callable[[], Session] = sessionmaker(engine, expire_on_commit=False)

    codec = _session_codec(settings)
    resolver = SessionResolver(factory, codec) if codec is not None else None
    if resolver is None:
        log.warning("no session key configured: every request will be unauthenticated")

    attach_identity(
        app,
        settings,
        session_factory=factory,
        codec=codec,
        authenticate=lambda request: resolver.resolve(request) if resolver is not None else None,
        audit_factory=AuditWriter,
        oidc=oidc,
    )

    def kyc_resolver(request: Request) -> KycPrincipal | None:
        return resolver.kyc_principal(request) if resolver is not None else None

    def sar_authenticate(request: object) -> SarPrincipal | None:
        return resolver.sar_principal(request) if resolver is not None else None

    kyc_attached = False
    wl = watchlist if watchlist is not None else _watchlist(settings.watchlist_file)
    if wl is not None:
        attach_kyc(app, session_factory=factory, principal_resolver=kyc_resolver, watchlist=wl)
        kyc_attached = True

    app.state.ingestion_service = IngestionFacade(
        session_factory=factory, audit_factory=AuditWriter, tokenizer=_tokenizer(settings)
    )
    app.state.ingestion_principal_resolver = (
        resolver.ingestion_principal if resolver is not None else (lambda _request: None)
    )
    if ledger is None:
        if findings is None:
            findings = DetectionFindingsSource(factory)
        ledger = IngestedLedgerReader(factory, DbCaseAccountLookup(factory), findings)

    sar_attached = False
    drafting_queue = queue
    if ledger is not None:
        gateway = model if model is not None else _model_gateway(settings)
        retriever = guidance if guidance is not None else _guidance(settings, factory)
        worker = build_worker(
            session_factory=factory,
            audit_factory=AuditWriter,
            ledger=ledger,
            model=gateway,
            guidance=retriever,
        )
        if drafting_queue is None:
            if settings.queue_backend == "celery":
                # ADR-004: outbox row in the job's transaction; a separate worker runs it.
                stack = build_celery_queue(settings, factory, worker)
                drafting_queue = stack.queue
            else:
                drafting_queue = InProcessQueue()
        on_job_created = getattr(drafting_queue, "record_in_transaction", None)
        bind = getattr(drafting_queue, "bind", None)
        if callable(bind):
            bind(worker.run)
        configure_sar(
            app,
            build_runtime(
                session_factory=factory,
                audit_factory=AuditWriter,
                authenticate=sar_authenticate,
                ledger=ledger,
                case_access=case_access if case_access is not None else DbCaseAccess(factory),
                queue=drafting_queue,
                clock=lambda: datetime.now(UTC),
                guidance=retriever,
                on_job_created=on_job_created,
            ),
        )
        sar_attached = True

    # Detection's alert queue and rule versions need no ledger, so they attach with the resolver.
    # Without a session key nobody can authenticate and the routes answer 401.
    def detection_authenticate(request: object) -> DetectionPrincipal | None:
        return resolver.detection_principal(request) if resolver is not None else None

    configure_detection(
        app,
        build_detection_runtime(
            session_factory=factory,
            audit_factory=AuditWriter,
            authenticate=detection_authenticate,
            scope=account_scope if account_scope is not None else DbAccountScope(factory),
            clock=lambda: datetime.now(UTC),
        ),
    )

    composed = Composed(
        engine,
        factory,
        resolver,
        drafting_queue,
        kyc_attached,
        sar_attached,
        case_state_port=CaseSarStatePort(IdentityDirectory(factory)),
    )
    app.state.composed = composed
    return composed


def shutdown(composed: Composed) -> None:
    """Stop the drafting queue (if it has a thread pool) and release the connection pool."""
    stop = getattr(composed.queue, "shutdown", None)
    if callable(stop):
        stop()
    composed.engine.dispose()
