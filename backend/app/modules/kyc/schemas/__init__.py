"""Request and response schemas of the kyc module (TECH_SPEC section 3; FR-KYC-01).

Requests refuse unknown fields (``extra="forbid"``), so a client cannot send an ID number field:
there is none, and any extra key is a 422 that names the key, never a value (ADR-006). Responses
carry no identity-document number either; a contract test walks both and fails if one appears.
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field


class Role(StrEnum):
    """Role names as stored in role_assignment (migration 0001)."""

    ANALYST = "analyst"
    SENIOR_INVESTIGATOR = "senior_investigator"
    COMPLIANCE_OFFICER = "compliance_officer"
    ADMIN = "admin"
    AUDITOR = "auditor"
    PLATFORM_OPERATOR = "platform_operator"
    MODEL_RISK_VALIDATOR = "model_risk_validator"


_INVESTIGATORS = frozenset(
    {Role.ANALYST.value, Role.SENIOR_INVESTIGATOR.value, Role.COMPLIANCE_OFFICER.value}
)
_OFFICERS = frozenset({Role.COMPLIANCE_OFFICER.value})
# Deny by default: an action or role not listed here is refused. Admin and Auditor are not listed
# because customer data (C3 Restricted) is not part of their duties.
PERMISSIONS: dict[str, frozenset[str]] = {
    "read": _INVESTIGATORS,
    "create": _INVESTIGATORS,
    "attest": _INVESTIGATORS,
    "decide": _OFFICERS,
    "approve": _OFFICERS,
    "review": _OFFICERS,
    "legal_hold": _OFFICERS,
    "erase": _OFFICERS,
}


@dataclass(frozen=True, slots=True)
class Principal:
    """The signed-in caller as the identity layer reports it. The role is never client input."""

    user_id: uuid.UUID
    tenant_id: uuid.UUID
    role: str


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)


class ApplicationCreate(_Strict):
    full_name: str = Field(max_length=400)
    aliases: list[str] = Field(default_factory=list, max_length=10)
    address: str = Field(default="", max_length=400)
    country: str = Field(default="", max_length=20)
    mobile: str = Field(default="", max_length=60)
    document_type: str = Field(default="other", max_length=60)
    issuing_country: str = Field(default="", max_length=20)
    document_expiry: str = Field(default="", max_length=20)
    kyc_status: str = Field(default="pending", max_length=60)
    product: str = Field(default="current_account", max_length=60)
    channel: str = Field(default="branch", max_length=60)
    pep_declared: bool = False
    photo_base64: str | None = Field(default=None, max_length=4_000_000)


class AttestationCreate(_Strict):
    status: Literal["verified", "failed", "not_checked"]
    vendor_ref: str = Field(max_length=200)
    attested_on: date


class DecisionCreate(_Strict):
    decision: Literal["clear", "escalate"]
    reason: str = Field(min_length=1, max_length=1000)


class LegalHoldUpdate(_Strict):
    legal_hold: bool


class FactorOut(BaseModel):
    factor: str
    value: str
    points: int
    forces_high: bool = False


class RatingOut(BaseModel):
    rating: str
    score: int
    policy_version: str
    computed_at: datetime
    factors: list[FactorOut]


class AttestationOut(BaseModel):
    id: uuid.UUID
    status: str
    vendor_ref: str
    attested_on: date


class DecisionOut(BaseModel):
    id: uuid.UUID
    decision: str
    status: str
    reason: str
    decided_by_id: uuid.UUID
    approver_id: uuid.UUID | None
    decided_at: datetime
    approved_at: datetime | None


class ApplicationSummary(BaseModel):
    id: uuid.UUID
    full_name: str
    status: str
    alert: bool
    alternate_identity: bool
    risk_rating: str | None
    next_review_due: date | None
    created_at: datetime


class ApplicationOut(ApplicationSummary):
    aliases: list[str]
    address: str
    country: str
    mobile_masked: str
    document_type: str
    issuing_country: str
    document_expiry: date | None
    kyc_status: str
    product: str
    channel: str
    pep_declared: bool
    legal_hold: bool
    retention_until: date | None
    watchlist_version: str
    requires_human_decision: bool = True
    screening: dict[str, Any]
    rating: RatingOut | None
    attestations: list[AttestationOut]
    decisions: list[DecisionOut]
    erased_at: datetime | None


class ApplicationList(BaseModel):
    items: list[ApplicationSummary]
    total: int
    pending_review: int


class ErasureOut(BaseModel):
    id: uuid.UUID
    status: str
    erased_at: datetime


class MetaOut(BaseModel):
    document_types: list[str]
    kyc_statuses: list[str]
    attestation_statuses: list[str]
    products: list[str]
    channels: list[str]
    countries: list[dict[str, str]]
    face_threshold_calibrated: bool


# ---------------------------------------------------------------- errors (api and service)


class KycInputError(ValueError):
    """Invalid onboarding input. ``fields`` maps field name to a reason; no value is echoed."""

    def __init__(self, fields: dict[str, str] | str) -> None:
        if isinstance(fields, str):
            fields = {"input": fields}
        self.fields: dict[str, str] = dict(fields)
        super().__init__("; ".join(self.fields.values()))

    def as_detail(self) -> list[dict[str, str]]:
        return [{"field": f, "reason": r} for f, r in self.fields.items()]


class PermissionDeniedError(PermissionError):
    """The role is not allowed to do this. The message names the action only."""


class ApplicationNotFoundError(LookupError):
    """No such application in this tenant."""


class StateConflictError(ValueError):
    """The action is not allowed in the application's current state."""


class FourEyesError(ValueError):
    """The second approver is the same person as the first (FR-KYC-06)."""


class ErasureBlockedError(ValueError):
    """Erasure refused. ``reason`` is ``legal_hold``, ``retention`` or ``already_erased``."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"erasure blocked: {reason}")
        self.reason = reason


class KycPort(Protocol):
    """What the api layer calls. The composition root injects the implementation, so the api
    package never imports the repository or models (import-linter layer rule)."""

    def create(self, principal: Principal, body: ApplicationCreate) -> ApplicationOut: ...
    def get(self, principal: Principal, application_id: uuid.UUID) -> ApplicationOut: ...
    def list(
        self, principal: Principal, *, status: str | None, alert: bool | None
    ) -> ApplicationList: ...
    def attest(
        self, principal: Principal, application_id: uuid.UUID, body: AttestationCreate
    ) -> ApplicationOut: ...
    def decide(
        self, principal: Principal, application_id: uuid.UUID, body: DecisionCreate
    ) -> ApplicationOut: ...
    def approve(
        self, principal: Principal, application_id: uuid.UUID, decision_id: uuid.UUID
    ) -> ApplicationOut: ...
    def due_reviews(self, principal: Principal, as_of: date | None) -> ApplicationList: ...
    def complete_review(
        self, principal: Principal, application_id: uuid.UUID
    ) -> ApplicationOut: ...
    def set_legal_hold(
        self, principal: Principal, application_id: uuid.UUID, body: LegalHoldUpdate
    ) -> ApplicationOut: ...
    def erase(self, principal: Principal, application_id: uuid.UUID) -> ErasureOut: ...
    def record_denied(self, principal: Principal | None, action: str) -> None: ...
    def meta(self) -> MetaOut: ...
