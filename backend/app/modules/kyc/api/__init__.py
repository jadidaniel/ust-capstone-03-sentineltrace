"""HTTP routes of the kyc module (TECH_SPEC section 3; FR-KYC-01 to FR-KYC-08).

Deny by default: a request with no resolvable principal is 401, and every route names the action
it needs; a role outside the action's list is 403 and is audited as ``access.denied``. Problem
documents name fields and rules only, never a submitted value (NFR-07).

The service and the principal resolver are injected through ``app.state`` by the composition
root: ``kyc_service`` (a ``KycPort``) and ``principal_resolver`` (request to ``Principal`` or None).
If either is missing the route answers 503 and does nothing (fail closed). This package imports
neither the repository nor the models.
"""

import uuid
from collections.abc import Callable, Coroutine
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from app.core.errors import PROBLEM_MEDIA_TYPE, FieldError, build_problem, problem_response
from app.modules.kyc.schemas import (
    PERMISSIONS,
    ApplicationCreate,
    ApplicationList,
    ApplicationNotFoundError,
    ApplicationOut,
    AttestationCreate,
    DecisionCreate,
    ErasureBlockedError,
    ErasureOut,
    FourEyesError,
    KycInputError,
    KycPort,
    LegalHoldUpdate,
    MetaOut,
    PermissionDeniedError,
    Principal,
    StateConflictError,
)

_PRINCIPAL_RESOLVER = "principal_resolver"
_SERVICE = "kyc_service"


class _UnavailableError(Exception):
    pass


class _UnauthenticatedError(Exception):
    pass


def _service(request: Request) -> KycPort:
    service = getattr(request.app.state, _SERVICE, None)
    if service is None:
        raise _UnavailableError
    return service  # type: ignore[no-any-return]


def _principal(request: Request) -> Principal:
    resolver: Callable[[Request], Principal | None] | None = getattr(
        request.app.state, _PRINCIPAL_RESOLVER, None
    )
    if resolver is None:
        raise _UnauthenticatedError
    principal = resolver(request)
    if principal is None:
        raise _UnauthenticatedError
    return principal


Service = Annotated[KycPort, Depends(_service)]
Caller = Annotated[Principal, Depends(_principal)]


def _problem(
    status: int, slug: str, title: str, errors: list[FieldError] | None = None
) -> JSONResponse:
    return problem_response(status=status, slug=slug, title=title, errors=errors or [])


def _guard(service: KycPort, principal: Principal, action: str) -> None:
    """Refuse and audit before the service runs. The service re-checks the same table."""
    if principal.role not in PERMISSIONS.get(action, frozenset()):
        service.record_denied(principal, action)
        raise PermissionDeniedError(f"role is not allowed to {action}")


class KycRoute(APIRoute):
    """Turns service errors into problem documents that name fields and rules, never values."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original = super().get_route_handler()

        async def handler(request: Request) -> Response:
            try:
                return await original(request)
            except _UnavailableError:
                return _problem(503, "kyc-unavailable", "KYC service is not available")
            except _UnauthenticatedError:
                return _problem(401, "unauthenticated", "Authentication required")
            except KycInputError as exc:
                errors = [FieldError(field=f, reason=r) for f, r in exc.fields.items()]
                body = build_problem(
                    status=422, slug="validation", title="Validation failed", errors=errors
                )
                # build_problem reduces reasons to rule codes; the sentences here are fixed
                # text chosen by code and contain no value, so they are returned as they are.
                body["errors"] = exc.as_detail()
                return JSONResponse(body, status_code=422, media_type=PROBLEM_MEDIA_TYPE)
            except PermissionDeniedError:
                return _problem(403, "forbidden", "Forbidden")
            except ApplicationNotFoundError:
                return _problem(404, "not-found", "Not Found")
            except FourEyesError:
                return _problem(403, "four-eyes", "A different officer must approve")
            except StateConflictError:
                return _problem(409, "state-conflict", "Not allowed in the current state")
            except ErasureBlockedError as exc:
                return _problem(
                    409,
                    "erasure-blocked",
                    "Erasure blocked",
                    [FieldError(field="erasure", reason=exc.reason)],
                )

        return handler


router = APIRouter(tags=["kyc"], route_class=KycRoute)


@router.get("/meta", response_model=MetaOut)
def meta(service: Service, principal: Caller) -> MetaOut:
    _guard(service, principal, "read")
    return service.meta()


@router.post("/applications", response_model=ApplicationOut, status_code=201)
def create_application(
    body: ApplicationCreate, service: Service, principal: Caller
) -> ApplicationOut:
    _guard(service, principal, "create")
    return service.create(principal, body)


@router.get("/applications", response_model=ApplicationList)
def list_applications(
    service: Service,
    principal: Caller,
    status: Annotated[str | None, Query(max_length=30)] = None,
    alert: bool | None = None,
) -> ApplicationList:
    _guard(service, principal, "read")
    return service.list(principal, status=status, alert=alert)


@router.get("/reviews/due", response_model=ApplicationList)
def due_reviews(service: Service, principal: Caller, as_of: date | None = None) -> ApplicationList:
    _guard(service, principal, "read")
    return service.due_reviews(principal, as_of)


@router.get("/applications/{application_id}", response_model=ApplicationOut)
def get_application(
    application_id: uuid.UUID, service: Service, principal: Caller
) -> ApplicationOut:
    _guard(service, principal, "read")
    return service.get(principal, application_id)


@router.post("/applications/{application_id}/attestations", response_model=ApplicationOut)
def record_attestation(
    application_id: uuid.UUID,
    body: AttestationCreate,
    service: Service,
    principal: Caller,
) -> ApplicationOut:
    _guard(service, principal, "attest")
    return service.attest(principal, application_id, body)


@router.post("/applications/{application_id}/decisions", response_model=ApplicationOut)
def decide(
    application_id: uuid.UUID,
    body: DecisionCreate,
    service: Service,
    principal: Caller,
) -> ApplicationOut:
    _guard(service, principal, "decide")
    return service.decide(principal, application_id, body)


@router.post(
    "/applications/{application_id}/decisions/{decision_id}/approve",
    response_model=ApplicationOut,
)
def approve(
    application_id: uuid.UUID,
    decision_id: uuid.UUID,
    service: Service,
    principal: Caller,
) -> ApplicationOut:
    _guard(service, principal, "approve")
    return service.approve(principal, application_id, decision_id)


@router.post("/applications/{application_id}/review", response_model=ApplicationOut)
def complete_review(
    application_id: uuid.UUID, service: Service, principal: Caller
) -> ApplicationOut:
    _guard(service, principal, "review")
    return service.complete_review(principal, application_id)


@router.put("/applications/{application_id}/legal-hold", response_model=ApplicationOut)
def set_legal_hold(
    application_id: uuid.UUID,
    body: LegalHoldUpdate,
    service: Service,
    principal: Caller,
) -> ApplicationOut:
    _guard(service, principal, "legal_hold")
    return service.set_legal_hold(principal, application_id, body)


@router.delete("/applications/{application_id}", response_model=ErasureOut)
def erase(application_id: uuid.UUID, service: Service, principal: Caller) -> ErasureOut:
    _guard(service, principal, "erase")
    return service.erase(principal, application_id)
