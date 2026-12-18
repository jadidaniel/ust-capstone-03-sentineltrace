"""HTTP routes of the ingestion module (TECH_SPEC section 3.1; FR-ING-01, FR-ING-02, FR-ING-04).

Deny by default: a request with no resolvable principal is 401, and a role outside the action's
list is 403 and audited as ``access.denied``. Problem documents name fields, rows and rules,
never a submitted value (NFR-07).

The service and the principal resolver are injected through ``app.state`` by the composition
root: ``ingestion_service`` (an ``IngestionPort``) and ``ingestion_principal_resolver``. If either
is missing the route answers 503 and does nothing (fail closed). This package imports neither the
repository nor the models.
"""

import uuid
from collections.abc import Callable, Coroutine
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, Header, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from app.core.errors import PROBLEM_MEDIA_TYPE, FieldError, build_problem, problem_response
from app.modules.ingestion.schemas import (
    PERMISSIONS,
    BatchNotFoundError,
    BatchOut,
    EventOut,
    IdempotencyConflictError,
    IngestionPort,
    PermissionDeniedError,
    Principal,
    QuarantineReport,
    TransactionEvent,
)
from app.modules.ingestion.schemas.contract import MAX_FILE_BYTES

_SERVICE = "ingestion_service"
_RESOLVER = "ingestion_principal_resolver"
_KEY_PATTERN = r"^[A-Za-z0-9._:\-]{8,128}$"


class _UnavailableError(Exception):
    pass


class _UnauthenticatedError(Exception):
    pass


def _service(request: Request) -> IngestionPort:
    service = getattr(request.app.state, _SERVICE, None)
    if service is None:
        raise _UnavailableError
    return service  # type: ignore[no-any-return]


def _principal(request: Request) -> Principal:
    resolver: Callable[[Request], Principal | None] | None = getattr(
        request.app.state, _RESOLVER, None
    )
    principal = resolver(request) if resolver is not None else None
    if principal is None:
        raise _UnauthenticatedError
    return principal


Service = Annotated[IngestionPort, Depends(_service)]
Caller = Annotated[Principal, Depends(_principal)]


def _guard(service: IngestionPort, principal: Principal, action: str) -> None:
    """Refuse and audit before the service runs. The service re-checks the same table."""
    if not (principal.roles & PERMISSIONS.get(action, frozenset())):
        service.record_denied(principal, action)
        raise PermissionDeniedError(action)


def _problem(
    status: int, slug: str, title: str, errors: list[FieldError] | None = None
) -> JSONResponse:
    return problem_response(status=status, slug=slug, title=title, errors=errors or [])


def _rejected(errors: list[dict[str, Any]], batch_id: uuid.UUID) -> JSONResponse:
    """422 for a file that broke the contract: field names, rules and row numbers only."""
    body = build_problem(
        status=422,
        slug="validation",
        title="Validation failed",
        errors=[FieldError(field=str(e["field"]), reason=str(e["rule"])) for e in errors],
    )
    # build_problem keeps the field and rule; add the row number where one applies.
    for shaped, source in zip(body.get("errors", []), errors, strict=False):
        if "row" in source:
            shaped["row"] = int(source["row"])
    body["batch_id"] = str(batch_id)
    return JSONResponse(body, status_code=422, media_type=PROBLEM_MEDIA_TYPE)


class IngestionRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original = super().get_route_handler()

        async def handler(request: Request) -> Response:
            try:
                return await original(request)
            except _UnavailableError:
                return _problem(503, "ingestion-unavailable", "Ingestion is not available")
            except _UnauthenticatedError:
                return _problem(401, "unauthenticated", "Authentication required")
            except PermissionDeniedError:
                return _problem(403, "forbidden", "Forbidden")
            except BatchNotFoundError:
                return _problem(404, "not-found", "Not Found")
            except IdempotencyConflictError:
                return _problem(
                    409,
                    "idempotency-conflict",
                    "Idempotency-Key was used with a different request",
                    [FieldError(field="Idempotency-Key", reason="reused_with_different_body")],
                )

        return handler


router = APIRouter(tags=["ingestion"], route_class=IngestionRoute)


def _format_of(filename: str | None) -> str:
    name = (filename or "").lower()
    if name.endswith(".csv"):
        return "csv"
    if name.endswith(".parquet"):
        return "parquet"
    return "unsupported"


@router.post("/ingestion/batches", response_model=BatchOut, status_code=201)
def create_batch(
    service: Service,
    principal: Caller,
    file: Annotated[UploadFile, File()],
    source: Annotated[str, Form(max_length=64)] = "",
) -> Response:
    _guard(service, principal, "load_batch")
    # One byte over the limit is enough for the service to reject the file; never read more.
    content = file.file.read(MAX_FILE_BYTES + 1)
    batch = service.load_file(
        principal,
        content=content,
        source=source or file.filename or "upload",
        file_format=_format_of(file.filename),
    )
    if batch.status == "rejected":
        return _rejected(batch.errors, batch.id)
    return JSONResponse(batch.model_dump(mode="json"), status_code=201)


@router.get("/ingestion/batches/{batch_id}", response_model=BatchOut)
def get_batch(batch_id: uuid.UUID, service: Service, principal: Caller) -> BatchOut:
    _guard(service, principal, "read_batch")
    return service.get_batch(principal, batch_id)


@router.get("/ingestion/batches/{batch_id}/quarantine", response_model=QuarantineReport)
def quarantine_report(batch_id: uuid.UUID, service: Service, principal: Caller) -> QuarantineReport:
    _guard(service, principal, "read_batch")
    return service.quarantine_report(principal, batch_id)


@router.post("/events/transactions", response_model=EventOut)
def push_event(
    body: TransactionEvent,
    service: Service,
    principal: Caller,
    idempotency_key: Annotated[
        str | None, Header(alias="Idempotency-Key", pattern=_KEY_PATTERN)
    ] = None,
) -> Response:
    _guard(service, principal, "push_event")
    if idempotency_key is None:
        return _problem(
            400,
            "idempotency-key-required",
            "Idempotency-Key header is required",
            [FieldError(field="Idempotency-Key", reason="required")],
        )
    status_code, out = service.push_event(principal, body, idempotency_key)
    if out.status == "quarantined":
        return _problem(
            422,
            "validation",
            "Validation failed",
            [FieldError(field=str(e["field"]), reason=str(e["rule"])) for e in out.errors],
        )
    return JSONResponse(out.model_dump(mode="json"), status_code=status_code)
