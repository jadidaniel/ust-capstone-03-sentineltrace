"""KYC onboarding service (FR-KYC-01 to FR-KYC-08).

Rules held here:
- Roles are checked before anything else and default to denied (``require``).
- Every attribute is screened on its own; the result is a lead for an officer. Nothing here
  clears, rejects or freezes a customer by itself. Face matching is triage only.
- A high-risk clear needs a second, different officer (four-eyes); the database also refuses
  ``approver_id = decided_by_id``.
- No ID number is accepted, stored or logged. Errors name the field, never a value.
- Every action writes one audit event through the ``AuditRecorder`` it receives, in the caller's
  session; if that raises, the caller must not commit (FR-AUD-04). Payload references are IDs only.
- The service never commits; the caller owns the transaction.

This module imports only the audit schemas, never the audit service or repository.
"""

from __future__ import annotations

import base64
import binascii
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Protocol

from sqlalchemy.orm import Session

from app.modules.audit.schemas import AuditEventType, AuditRecorder
from app.modules.kyc.models import (
    KycApplication,
    KycAttestation,
    KycDecision,
    KycRiskRating,
)
from app.modules.kyc.repository import KycRepository
from app.modules.kyc.schemas import (
    PERMISSIONS,
    ApplicationList,
    ApplicationNotFoundError,
    ApplicationOut,
    ApplicationSummary,
    AttestationOut,
    DecisionOut,
    ErasureBlockedError,
    ErasureOut,
    FactorOut,
    FourEyesError,
    KycInputError,
    PermissionDeniedError,
    Principal,
    RatingOut,
    StateConflictError,
)
from app.modules.kyc.service.photo import sanitize_photo
from app.modules.kyc.service.risk import (
    CHANNELS,
    PRODUCTS,
    KycPolicy,
    build_factors,
    next_review_date,
    rating_from_factors,
)
from app.modules.kyc.service.screening import KycResult, WatchEntry, screen_profile
from app.modules.kyc.service.validation import (
    CustomerIntake,
    contains_id_number,
    reject_id_numbers,
    validate_intake,
    validate_name,
)

# ------------------------------------------------------------------ roles (deny by default)


def require(principal: Principal, action: str) -> None:
    """Raise unless the principal's role is listed for the action. An unknown action is denied."""
    if principal.role not in PERMISSIONS.get(action, frozenset()):
        raise PermissionDeniedError(f"role is not allowed to {action}")


# ------------------------------------------------------------------ providers


class WatchlistProvider(Protocol):
    """Where the screening list comes from (the screening module owns list versions)."""

    @property
    def version(self) -> str: ...

    def entries(self) -> list[WatchEntry]: ...


class FaceScreener(Protocol):
    def screen(self, photo_png: bytes) -> dict[str, Any]: ...


@dataclass(frozen=True)
class StaticWatchlist:
    list_entries: tuple[WatchEntry, ...]
    list_version: str = "static"

    @property
    def version(self) -> str:
        return self.list_version

    def entries(self) -> list[WatchEntry]:
        return list(self.list_entries)


# ------------------------------------------------------------------ helpers

_VENDOR_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{2,63}$")
_BARE_NUMBER_RE = re.compile(r"^\d{9,}$")


def _now() -> datetime:
    return datetime.now(UTC)


def _ref(application_id: uuid.UUID) -> tuple[str, ...]:
    return (f"kyc_application:{application_id}",)


def _get(repo: KycRepository, principal: Principal, application_id: uuid.UUID) -> KycApplication:
    application = repo.get_application(principal.tenant_id, application_id)
    if application is None:
        raise ApplicationNotFoundError("application not found in this tenant")
    return application


def _decode_photo(photo_base64: str | None) -> bytes | None:
    if photo_base64 is None:
        return None
    try:
        return base64.b64decode(photo_base64, validate=True)
    except (binascii.Error, ValueError):
        raise KycInputError({"photo": "photo must be base64 encoded"}) from None


def _intake_of(application: KycApplication) -> CustomerIntake:
    return CustomerIntake(
        full_name=application.full_name,
        mobile_masked=application.mobile_masked,
        address=application.address,
        country=application.country,
        document_type=application.document_type,
        issuing_country=application.issuing_country,
        document_expiry=(
            application.document_expiry.isoformat() if application.document_expiry else ""
        ),
        kyc_status=application.kyc_status,
        id_verification="not_checked",
    )


def _latest_attestation_status(repo: KycRepository, application: KycApplication) -> str:
    rows = repo.attestations(application.tenant_id, application.id)
    return rows[-1].status if rows else "not_checked"


def _screen(
    application: KycApplication,
    watchlist: WatchlistProvider,
    *,
    image: dict[str, Any] | None,
    today: date,
) -> KycResult:
    return screen_profile(
        _intake_of(application),
        watchlist.entries(),
        aliases=tuple(application.aliases),
        image=image,
        today=today,
    )


def _apply_screening(application: KycApplication, result: KycResult, version: str) -> None:
    application.screening_result = result.as_dict()
    application.alert = result.alert
    application.alternate_identity = result.alternate_identity
    application.watchlist_version = version


def _rate(
    repo: KycRepository,
    application: KycApplication,
    policy: KycPolicy,
    attestation_status: str,
) -> KycRiskRating:
    factors = build_factors(
        policy,
        country=application.country,
        product=application.product,
        channel=application.channel,
        pep=application.pep_declared,
        screening=application.screening_result,
        attestation_status=attestation_status,
    )
    rating, score = rating_from_factors(policy, factors)
    row = KycRiskRating(
        id=uuid.uuid4(),
        tenant_id=application.tenant_id,
        application_id=application.id,
        rating=rating,
        score=score,
        factors=factors,
        policy_version=policy.version,
        computed_at=_now(),
    )
    repo.add_rating(row)
    application.risk_rating = rating
    return row


# ------------------------------------------------------------------ intake and screening


def create_application(
    session: Session,
    *,
    principal: Principal,
    form: dict[str, Any],
    audit: AuditRecorder,
    watchlist: WatchlistProvider,
    policy: KycPolicy,
    photo_base64: str | None = None,
    face_screener: FaceScreener | None = None,
    today: date | None = None,
) -> ApplicationOut:
    """FR-KYC-01, -02, -04, -05: validate, screen each attribute, rate, store, audit."""
    require(principal, "create")
    today = today or date.today()
    errors: dict[str, str] = {}

    intake: CustomerIntake | None = None
    try:
        intake = validate_intake(form, today)
    except KycInputError as exc:
        errors.update(exc.fields)

    aliases: list[str] = []
    for raw in form.get("aliases") or []:
        try:
            aliases.append(validate_name(raw))
        except KycInputError:
            errors["aliases"] = "each alias must be a valid name; ID-shaped values are refused"
            break

    product = str(form.get("product") or "current_account")
    channel = str(form.get("channel") or "branch")
    if product not in PRODUCTS:
        errors["product"] = "product is not an allowed value"
    if channel not in CHANNELS:
        errors["channel"] = "channel is not an allowed value"

    photo_png: bytes | None = None
    try:
        raw_photo = _decode_photo(photo_base64)
        if raw_photo is not None:
            photo_png = sanitize_photo(raw_photo)
    except KycInputError as exc:
        errors.update(exc.fields)

    if errors or intake is None:
        raise KycInputError(errors or {"input": "invalid input"})

    image_result: dict[str, Any] | None = None
    if photo_png is not None:
        image_result = (
            face_screener.screen(photo_png)
            if face_screener is not None
            else {
                "status": "not_screened",
                "triggers_alert": False,
                "note": "image screening is not configured",
            }
        )
    expiry = date.fromisoformat(intake.document_expiry) if intake.document_expiry else None
    retention = (
        date(today.year + policy.retention_years, today.month, min(today.day, 28))
        if policy.retention_years
        else None
    )
    now = _now()
    application = KycApplication(
        id=uuid.uuid4(),
        tenant_id=principal.tenant_id,
        created_by_id=principal.user_id,
        full_name=intake.full_name,
        aliases=aliases,
        address=intake.address,
        country=intake.country,
        mobile_masked=intake.mobile_masked,
        document_type=intake.document_type,
        issuing_country=intake.issuing_country,
        document_expiry=expiry,
        kyc_status=intake.kyc_status,
        product=product,
        channel=channel,
        pep_declared=bool(form.get("pep_declared")),
        status="screened",
        retention_until=retention,
        version=1,
        created_at=now,
        updated_at=now,
    )
    result = screen_profile(
        intake, watchlist.entries(), aliases=tuple(aliases), image=image_result, today=today
    )
    _apply_screening(application, result, watchlist.version)
    repo = KycRepository(session)
    repo.add_application(application)
    _rate(repo, application, policy, "not_checked")
    session.flush()
    audit.record(
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        case_id=None,
        event_type=AuditEventType.KYC_APPLICATION_CREATED,
        payload_refs=_ref(application.id),
    )
    return _view(repo, application)


# ------------------------------------------------------------------ attestation


def record_attestation(
    session: Session,
    *,
    principal: Principal,
    application_id: uuid.UUID,
    status: str,
    vendor_ref: str,
    attested_on: date,
    audit: AuditRecorder,
    policy: KycPolicy,
) -> ApplicationOut:
    """FR-KYC-03: store the vendor attestation fields only, then re-rate."""
    require(principal, "attest")
    repo = KycRepository(session)
    application = _get(repo, principal, application_id)
    if application.status == "erased":
        raise StateConflictError("application has been erased")
    if status not in ("verified", "failed", "not_checked"):
        raise KycInputError({"status": "status is not an allowed value"})
    if not _VENDOR_REF_RE.fullmatch(vendor_ref) or _BARE_NUMBER_RE.fullmatch(vendor_ref):
        raise KycInputError(
            {"vendor_ref": "vendor_ref must be the vendor's reference, not a number or ID value"}
        )
    if contains_id_number(vendor_ref):
        raise KycInputError({"vendor_ref": "vendor_ref looks like it contains an ID number"})
    if attested_on > date.today():
        raise KycInputError({"attested_on": "attested_on cannot be in the future"})
    repo.add_attestation(
        KycAttestation(
            id=uuid.uuid4(),
            tenant_id=principal.tenant_id,
            application_id=application.id,
            status=status,
            vendor_ref=vendor_ref,
            attested_on=attested_on,
            recorded_by_id=principal.user_id,
        )
    )
    rating = _rate(repo, application, policy, status)
    if (
        application.status == "cleared"
        and rating.rating == "high"
        and (application.next_review_due or date.max)
        > next_review_date(policy, "high", date.today())
    ):
        application.next_review_due = next_review_date(policy, "high", date.today())
    application.updated_at = _now()
    audit.record(
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        case_id=None,
        event_type=AuditEventType.KYC_ATTESTATION_RECORDED,
        payload_refs=_ref(application.id),
    )
    return _view(repo, application)


# ------------------------------------------------------------------ decisions


def _final_clear(application: KycApplication, policy: KycPolicy, today: date) -> None:
    application.status = "cleared"
    rating = application.risk_rating or "high"
    application.next_review_due = next_review_date(policy, rating, today)


def decide(
    session: Session,
    *,
    principal: Principal,
    application_id: uuid.UUID,
    decision: str,
    reason: str,
    audit: AuditRecorder,
    policy: KycPolicy,
    today: date | None = None,
) -> ApplicationOut:
    """FR-KYC-06: an officer clears or escalates with a reason. A high-risk clear waits."""
    require(principal, "decide")
    today = today or date.today()
    reason = " ".join(reason.split())
    if decision not in ("clear", "escalate"):
        raise KycInputError({"decision": "decision must be clear or escalate"})
    if not reason:
        raise KycInputError({"reason": "reason is required"})
    reject_id_numbers("reason", reason, bare_digits=True)
    repo = KycRepository(session)
    application = _get(repo, principal, application_id)
    if application.status not in ("screened", "clear_pending_approval"):
        raise StateConflictError("application is not awaiting an officer decision")
    now = _now()
    for earlier in repo.decisions(principal.tenant_id, application.id):
        if earlier.status == "pending_second_approval":
            earlier.status = "superseded"
    pending = decision == "clear" and application.risk_rating == "high"
    row = KycDecision(
        id=uuid.uuid4(),
        tenant_id=principal.tenant_id,
        application_id=application.id,
        decision=decision,
        status="pending_second_approval" if pending else "final",
        reason=reason,
        decided_by_id=principal.user_id,
        decided_at=now,
    )
    repo.add_decision(row)
    if decision == "escalate":
        application.status = "escalated"
        application.next_review_due = None
    elif pending:
        application.status = "clear_pending_approval"
    else:
        _final_clear(application, policy, today)
    application.updated_at = now
    application.version += 1
    audit.record(
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        case_id=None,
        event_type=AuditEventType.KYC_DECISION_RECORDED,
        payload_refs=(f"kyc_decision:{row.id}",),
    )
    return _view(repo, application)


def approve_clear(
    session: Session,
    *,
    principal: Principal,
    application_id: uuid.UUID,
    decision_id: uuid.UUID,
    audit: AuditRecorder,
    policy: KycPolicy,
    today: date | None = None,
) -> ApplicationOut:
    """FR-KYC-06: a different officer confirms a high-risk clear. Self-approval is refused."""
    require(principal, "approve")
    today = today or date.today()
    repo = KycRepository(session)
    application = _get(repo, principal, application_id)
    row = repo.get_decision(principal.tenant_id, decision_id)
    if (
        row is None
        or row.application_id != application.id
        or row.status != "pending_second_approval"
        or application.status != "clear_pending_approval"
    ):
        raise StateConflictError("no clear decision is waiting for a second approver")
    if row.decided_by_id == principal.user_id:
        raise FourEyesError("the officer who recorded the clear cannot approve it")
    now = _now()
    row.approver_id = principal.user_id
    row.approved_at = now
    row.status = "final"
    _final_clear(application, policy, today)
    application.updated_at = now
    application.version += 1
    audit.record(
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        case_id=None,
        event_type=AuditEventType.KYC_DECISION_APPROVED,
        payload_refs=(f"kyc_decision:{row.id}",),
    )
    return _view(repo, application)


# ------------------------------------------------------------------ periodic review


def due_reviews(
    session: Session, *, principal: Principal, as_of: date | None = None
) -> ApplicationList:
    """FR-KYC-07: cleared customers whose review date has arrived."""
    require(principal, "read")
    rows = KycRepository(session).due_reviews(principal.tenant_id, as_of or date.today())
    return _list_of(rows)


def complete_review(
    session: Session,
    *,
    principal: Principal,
    application_id: uuid.UUID,
    audit: AuditRecorder,
    watchlist: WatchlistProvider,
    policy: KycPolicy,
    today: date | None = None,
) -> ApplicationOut:
    """Re-screen a due customer and set the next review date. A new alert reopens the case."""
    require(principal, "review")
    today = today or date.today()
    repo = KycRepository(session)
    application = _get(repo, principal, application_id)
    if application.status != "cleared":
        raise StateConflictError("only a cleared application has a periodic review")
    previous_image = next(
        (
            a
            for a in application.screening_result.get("attributes", [])
            if a["attribute"] == "image"
        ),
        None,
    )
    result = _screen(application, watchlist, image=previous_image, today=today)
    _apply_screening(application, result, watchlist.version)
    _rate(repo, application, policy, _latest_attestation_status(repo, application))
    if result.alert:
        application.status = "screened"  # back to an officer; the earlier clear stays on record
        application.next_review_due = None
    else:
        application.next_review_due = next_review_date(
            policy, application.risk_rating or "high", today
        )
    application.updated_at = _now()
    application.version += 1
    audit.record(
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        case_id=None,
        event_type=AuditEventType.KYC_REVIEW_COMPLETED,
        payload_refs=_ref(application.id),
    )
    return _view(repo, application)


# ------------------------------------------------------------------ legal hold and erasure


def set_legal_hold(
    session: Session,
    *,
    principal: Principal,
    application_id: uuid.UUID,
    legal_hold: bool,
    audit: AuditRecorder,
) -> ApplicationOut:
    require(principal, "legal_hold")
    repo = KycRepository(session)
    application = _get(repo, principal, application_id)
    if application.status == "erased":
        raise StateConflictError("application has been erased")
    application.legal_hold = legal_hold
    application.updated_at = _now()
    audit.record(
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        case_id=None,
        event_type=AuditEventType.KYC_LEGAL_HOLD_CHANGED,
        payload_refs=_ref(application.id),
    )
    return _view(repo, application)


def erase(
    session: Session,
    *,
    principal: Principal,
    application_id: uuid.UUID,
    audit: AuditRecorder,
    today: date | None = None,
) -> ErasureOut:
    """FR-KYC-08: refuse under legal hold or retention; otherwise clear the record and derived data.

    The row stays as a tombstone (ID, tenant, status, timestamps) so the audit trail still resolves;
    the audit event carries the application ID only.
    """
    require(principal, "erase")
    today = today or date.today()
    repo = KycRepository(session)
    application = _get(repo, principal, application_id)
    if application.status == "erased":
        raise ErasureBlockedError("already_erased")
    if application.legal_hold:
        raise ErasureBlockedError("legal_hold")
    if application.retention_until is not None and application.retention_until > today:
        raise ErasureBlockedError("retention")
    now = _now()
    repo.delete_derived_data(principal.tenant_id, application.id)
    application.full_name = ""
    application.aliases = []
    application.address = ""
    application.country = ""
    application.mobile_masked = ""
    application.issuing_country = ""
    application.document_expiry = None
    application.screening_result = {}
    application.alert = False
    application.alternate_identity = False
    application.risk_rating = None
    application.next_review_due = None
    application.status = "erased"
    application.erased_at = now
    application.updated_at = now
    application.version += 1
    audit.record(
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        case_id=None,
        event_type=AuditEventType.KYC_ERASED,
        payload_refs=_ref(application.id),
    )
    return ErasureOut(id=application.id, status=application.status, erased_at=now)


# ------------------------------------------------------------------ reads


def get_application(
    session: Session, *, principal: Principal, application_id: uuid.UUID
) -> ApplicationOut:
    require(principal, "read")
    repo = KycRepository(session)
    return _view(repo, _get(repo, principal, application_id))


def list_applications(
    session: Session,
    *,
    principal: Principal,
    status: str | None = None,
    alert: bool | None = None,
) -> ApplicationList:
    require(principal, "read")
    rows = KycRepository(session).list_applications(principal.tenant_id, status=status, alert=alert)
    return _list_of(rows)


def _summary(application: KycApplication) -> ApplicationSummary:
    return ApplicationSummary(
        id=application.id,
        full_name=application.full_name,
        status=application.status,
        alert=application.alert,
        alternate_identity=application.alternate_identity,
        risk_rating=application.risk_rating,
        next_review_due=application.next_review_due,
        created_at=application.created_at,
    )


def _list_of(rows: Sequence[KycApplication]) -> ApplicationList:
    items = [_summary(r) for r in rows]
    pending = sum(1 for r in rows if r.status in ("screened", "clear_pending_approval"))
    return ApplicationList(items=items, total=len(items), pending_review=pending)


def _view(repo: KycRepository, application: KycApplication) -> ApplicationOut:
    ratings = repo.ratings(application.tenant_id, application.id)
    latest = ratings[-1] if ratings else None
    rating_out = (
        RatingOut(
            rating=latest.rating,
            score=latest.score,
            policy_version=latest.policy_version,
            computed_at=latest.computed_at,
            factors=[FactorOut(**f) for f in latest.factors],
        )
        if latest
        else None
    )
    summary = _summary(application)
    return ApplicationOut(
        **summary.model_dump(),
        aliases=list(application.aliases),
        address=application.address,
        country=application.country,
        mobile_masked=application.mobile_masked,
        document_type=application.document_type,
        issuing_country=application.issuing_country,
        document_expiry=application.document_expiry,
        kyc_status=application.kyc_status,
        product=application.product,
        channel=application.channel,
        pep_declared=application.pep_declared,
        legal_hold=application.legal_hold,
        retention_until=application.retention_until,
        watchlist_version=application.watchlist_version,
        screening=application.screening_result,
        rating=rating_out,
        attestations=[
            AttestationOut(
                id=a.id, status=a.status, vendor_ref=a.vendor_ref, attested_on=a.attested_on
            )
            for a in repo.attestations(application.tenant_id, application.id)
        ],
        decisions=[
            DecisionOut(
                id=d.id,
                decision=d.decision,
                status=d.status,
                reason=d.reason,
                decided_by_id=d.decided_by_id,
                approver_id=d.approver_id,
                decided_at=d.decided_at,
                approved_at=d.approved_at,
            )
            for d in repo.decisions(application.tenant_id, application.id)
        ],
        erased_at=application.erased_at,
    )


__all__ = [
    "ApplicationNotFoundError",
    "ErasureBlockedError",
    "FourEyesError",
    "KycInputError",
    "KycPolicy",
    "PermissionDeniedError",
    "StateConflictError",
    "StaticWatchlist",
    "approve_clear",
    "complete_review",
    "create_application",
    "decide",
    "due_reviews",
    "erase",
    "get_application",
    "list_applications",
    "record_attestation",
    "require",
    "set_legal_hold",
]
