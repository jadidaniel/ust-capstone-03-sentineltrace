"""Unit-of-work wrapper that implements ``KycPort`` for the api layer.

Each call opens a session, runs one service function, and commits. If the function or its audit
write raises, the session is rolled back, so no action is committed without its audit event
(FR-AUD-04, fail closed). The api package never imports this file; the composition root builds it.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import date
from typing import Any, TypeVar

from sqlalchemy.orm import Session

from app.modules.audit.schemas import AuditEventType, AuditRecorder
from app.modules.kyc import service as ops
from app.modules.kyc.schemas import (
    ApplicationCreate,
    ApplicationList,
    ApplicationOut,
    AttestationCreate,
    DecisionCreate,
    ErasureOut,
    LegalHoldUpdate,
    MetaOut,
    Principal,
)
from app.modules.kyc.service.countries import countries_by_name
from app.modules.kyc.service.image import THRESHOLD_CALIBRATED
from app.modules.kyc.service.risk import CHANNELS, PRODUCTS, KycPolicy
from app.modules.kyc.service.validation import DOCUMENT_TYPES, KYC_STATUSES

T = TypeVar("T")


class KycApplicationService:
    def __init__(
        self,
        *,
        session_factory: Callable[[], Session],
        audit_factory: Callable[[Session], AuditRecorder],
        watchlist: ops.WatchlistProvider,
        policy: KycPolicy | None = None,
        face_screener: ops.FaceScreener | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._audit_factory = audit_factory
        self._watchlist = watchlist
        self._policy = policy or KycPolicy()
        self._policy.validate()
        self._face = face_screener

    def _run(self, work: Callable[[Session, AuditRecorder], T]) -> T:
        session = self._session_factory()
        try:
            result = work(session, self._audit_factory(session))
            session.commit()
            return result
        except BaseException:
            session.rollback()
            raise
        finally:
            session.close()

    def create(self, principal: Principal, body: ApplicationCreate) -> ApplicationOut:
        form: dict[str, Any] = body.model_dump(exclude={"photo_base64"})
        return self._run(
            lambda s, a: ops.create_application(
                s,
                principal=principal,
                form=form,
                audit=a,
                watchlist=self._watchlist,
                policy=self._policy,
                photo_base64=body.photo_base64,
                face_screener=self._face,
            )
        )

    def get(self, principal: Principal, application_id: uuid.UUID) -> ApplicationOut:
        return self._run(
            lambda s, _a: ops.get_application(s, principal=principal, application_id=application_id)
        )

    def list(
        self, principal: Principal, *, status: str | None, alert: bool | None
    ) -> ApplicationList:
        return self._run(
            lambda s, _a: ops.list_applications(s, principal=principal, status=status, alert=alert)
        )

    def attest(
        self, principal: Principal, application_id: uuid.UUID, body: AttestationCreate
    ) -> ApplicationOut:
        return self._run(
            lambda s, a: ops.record_attestation(
                s,
                principal=principal,
                application_id=application_id,
                status=body.status,
                vendor_ref=body.vendor_ref,
                attested_on=body.attested_on,
                audit=a,
                policy=self._policy,
            )
        )

    def decide(
        self, principal: Principal, application_id: uuid.UUID, body: DecisionCreate
    ) -> ApplicationOut:
        return self._run(
            lambda s, a: ops.decide(
                s,
                principal=principal,
                application_id=application_id,
                decision=body.decision,
                reason=body.reason,
                audit=a,
                policy=self._policy,
            )
        )

    def approve(
        self, principal: Principal, application_id: uuid.UUID, decision_id: uuid.UUID
    ) -> ApplicationOut:
        return self._run(
            lambda s, a: ops.approve_clear(
                s,
                principal=principal,
                application_id=application_id,
                decision_id=decision_id,
                audit=a,
                policy=self._policy,
            )
        )

    def due_reviews(self, principal: Principal, as_of: date | None) -> ApplicationList:
        return self._run(lambda s, _a: ops.due_reviews(s, principal=principal, as_of=as_of))

    def complete_review(self, principal: Principal, application_id: uuid.UUID) -> ApplicationOut:
        return self._run(
            lambda s, a: ops.complete_review(
                s,
                principal=principal,
                application_id=application_id,
                audit=a,
                watchlist=self._watchlist,
                policy=self._policy,
            )
        )

    def set_legal_hold(
        self, principal: Principal, application_id: uuid.UUID, body: LegalHoldUpdate
    ) -> ApplicationOut:
        return self._run(
            lambda s, a: ops.set_legal_hold(
                s,
                principal=principal,
                application_id=application_id,
                legal_hold=body.legal_hold,
                audit=a,
            )
        )

    def erase(self, principal: Principal, application_id: uuid.UUID) -> ErasureOut:
        return self._run(
            lambda s, a: ops.erase(s, principal=principal, application_id=application_id, audit=a)
        )

    def record_denied(self, principal: Principal | None, action: str) -> None:
        """Audit a refused request in its own transaction. A failure here never grants access."""
        if principal is None or not action:
            return
        try:
            self._run(
                lambda _s, a: a.record(
                    tenant_id=principal.tenant_id,
                    actor_id=principal.user_id,
                    case_id=None,
                    event_type=AuditEventType.ACCESS_DENIED,
                )
            )
        except Exception:  # the request is already refused; do not mask that
            return

    def meta(self) -> MetaOut:
        return MetaOut(
            document_types=list(DOCUMENT_TYPES),
            kyc_statuses=list(KYC_STATUSES),
            attestation_statuses=["verified", "failed", "not_checked"],
            products=list(PRODUCTS),
            channels=list(CHANNELS),
            countries=countries_by_name(),
            face_threshold_calibrated=THRESHOLD_CALIBRATED,
        )


__all__ = ["KycApplicationService"]
