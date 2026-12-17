"""Persistence for KYC applications, attestations, risk ratings and decisions.

Every read takes the tenant ID, so one tenant never reads another's rows.
"""

import uuid
from collections.abc import Sequence
from datetime import date

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.modules.kyc.models import KycApplication, KycAttestation, KycDecision, KycRiskRating


class KycRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add_application(self, application: KycApplication) -> None:
        self._session.add(application)
        self._session.flush()

    def add_attestation(self, attestation: KycAttestation) -> None:
        self._session.add(attestation)
        self._session.flush()

    def add_rating(self, rating: KycRiskRating) -> None:
        self._session.add(rating)
        self._session.flush()

    def add_decision(self, decision: KycDecision) -> None:
        self._session.add(decision)
        self._session.flush()

    def get_application(
        self, tenant_id: uuid.UUID, application_id: uuid.UUID
    ) -> KycApplication | None:
        statement = select(KycApplication).where(
            KycApplication.tenant_id == tenant_id, KycApplication.id == application_id
        )
        return self._session.scalars(statement).first()

    def list_applications(
        self, tenant_id: uuid.UUID, *, status: str | None = None, alert: bool | None = None
    ) -> Sequence[KycApplication]:
        statement = select(KycApplication).where(KycApplication.tenant_id == tenant_id)
        if status is not None:
            statement = statement.where(KycApplication.status == status)
        if alert is not None:
            statement = statement.where(KycApplication.alert == alert)
        return self._session.scalars(
            statement.order_by(KycApplication.created_at, KycApplication.id)
        ).all()

    def due_reviews(self, tenant_id: uuid.UUID, as_of: date) -> Sequence[KycApplication]:
        statement = (
            select(KycApplication)
            .where(
                KycApplication.tenant_id == tenant_id,
                KycApplication.status == "cleared",
                KycApplication.next_review_due.is_not(None),
                KycApplication.next_review_due <= as_of,
            )
            .order_by(KycApplication.next_review_due, KycApplication.id)
        )
        return self._session.scalars(statement).all()

    def attestations(
        self, tenant_id: uuid.UUID, application_id: uuid.UUID
    ) -> Sequence[KycAttestation]:
        statement = (
            select(KycAttestation)
            .where(
                KycAttestation.tenant_id == tenant_id,
                KycAttestation.application_id == application_id,
            )
            .order_by(KycAttestation.created_at, KycAttestation.id)
        )
        return self._session.scalars(statement).all()

    def ratings(self, tenant_id: uuid.UUID, application_id: uuid.UUID) -> Sequence[KycRiskRating]:
        statement = (
            select(KycRiskRating)
            .where(
                KycRiskRating.tenant_id == tenant_id,
                KycRiskRating.application_id == application_id,
            )
            .order_by(KycRiskRating.computed_at, KycRiskRating.id)
        )
        return self._session.scalars(statement).all()

    def decisions(self, tenant_id: uuid.UUID, application_id: uuid.UUID) -> Sequence[KycDecision]:
        statement = (
            select(KycDecision)
            .where(KycDecision.tenant_id == tenant_id, KycDecision.application_id == application_id)
            .order_by(KycDecision.decided_at, KycDecision.id)
        )
        return self._session.scalars(statement).all()

    def get_decision(self, tenant_id: uuid.UUID, decision_id: uuid.UUID) -> KycDecision | None:
        statement = select(KycDecision).where(
            KycDecision.tenant_id == tenant_id, KycDecision.id == decision_id
        )
        return self._session.scalars(statement).first()

    def delete_derived_data(self, tenant_id: uuid.UUID, application_id: uuid.UUID) -> None:
        """Erasure: remove attestations and ratings. Decision rows stay with their text cleared."""
        for model in (KycAttestation, KycRiskRating):
            self._session.execute(
                delete(model).where(
                    model.tenant_id == tenant_id, model.application_id == application_id
                )
            )
        for decision in self.decisions(tenant_id, application_id):
            decision.reason = ""
        self._session.flush()
