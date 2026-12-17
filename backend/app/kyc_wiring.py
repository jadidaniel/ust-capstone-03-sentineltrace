"""Composition root for the KYC module (kept outside ``app/modules`` so the layer rules hold).

``attach_kyc`` puts a ``KycApplicationService`` and a principal resolver on ``app.state``, which is
where ``app.modules.kyc.api`` looks for them. Until the identity module can resolve a caller from a
session or token, nothing calls this in production, so the routes answer 401 or 503 (fail closed).
Tests call it with an in-memory database, a fake watchlist and a fake resolver.
"""

from collections.abc import Callable

from fastapi import FastAPI, Request
from sqlalchemy.orm import Session

from app.modules.audit.service import AuditWriter
from app.modules.kyc.schemas import Principal
from app.modules.kyc.service import FaceScreener, WatchlistProvider
from app.modules.kyc.service.facade import KycApplicationService
from app.modules.kyc.service.risk import KycPolicy


def attach_kyc(
    app: FastAPI,
    *,
    session_factory: Callable[[], Session],
    principal_resolver: Callable[[Request], Principal | None],
    watchlist: WatchlistProvider,
    policy: KycPolicy | None = None,
    face_screener: FaceScreener | None = None,
) -> KycApplicationService:
    service = KycApplicationService(
        session_factory=session_factory,
        audit_factory=AuditWriter,
        watchlist=watchlist,
        policy=policy,
        face_screener=face_screener,
    )
    app.state.kyc_service = service
    app.state.principal_resolver = principal_resolver
    return service
