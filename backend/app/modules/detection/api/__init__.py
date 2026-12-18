"""HTTP routes of the detection module (TECH_SPEC section 3.1): alert queue and rule versions.

The router is mounted under ``/api/v1`` by ``app.main``. It needs a ``DetectionRuntime`` on
``app.state.detection_runtime`` (see ``configure_detection``). Without one every route answers
503, and a request the runtime cannot authenticate gets 401: the module fails closed. Roles are
checked in the service, which denies by default and commits an ``access.denied`` event.

Errors are RFC 7807 problems naming a field and a rule, never a value.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response
from fastapi.responses import JSONResponse

from app.core.errors import PROBLEM_MEDIA_TYPE, FieldError, build_problem
from app.modules.detection.schemas.errors import (
    DetectionAccessDeniedError,
    DetectionConflictError,
    DetectionNotFoundError,
    DetectionValidationError,
)
from app.modules.detection.schemas.ports import DetectionOperations, DetectionRuntime, Principal
from app.modules.detection.schemas.views import (
    AlertDetailView,
    AlertPage,
    AlertQuery,
    RuleCreateRequest,
    RuleVersionView,
)

router = APIRouter(tags=["detection"])


def configure_detection(app: FastAPI, runtime: DetectionRuntime) -> None:
    """Attach the runtime. Called by the composition root (and by tests)."""
    app.state.detection_runtime = runtime


class _UnavailableError(Exception):
    pass


class _UnauthenticatedError(Exception):
    pass


def _runtime(request: Request) -> DetectionRuntime:
    runtime = getattr(request.app.state, "detection_runtime", None)
    if runtime is None:
        raise _UnavailableError
    return runtime


def _principal(
    request: Request, runtime: Annotated[DetectionRuntime, Depends(_runtime)]
) -> Principal:
    principal = runtime.authenticate(request)
    if principal is None:
        raise _UnauthenticatedError
    return principal


Rt = Annotated[DetectionRuntime, Depends(_runtime)]
Who = Annotated[Principal, Depends(_principal)]


def _run[T](runtime: DetectionRuntime, action: Callable[[DetectionOperations], T]) -> T:
    """One unit of work: commit on success, roll back on error, commit a denial's audit event."""
    session = runtime.session_factory()
    try:
        service = runtime.service_factory(session)
        try:
            result = action(service)
        except DetectionAccessDeniedError:
            session.commit()
            raise
        session.commit()
        return result
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _problem(
    status: int, slug: str, title: str, field: str | None = None, reason: str | None = None
) -> JSONResponse:
    errors = [FieldError(field=field, reason=reason)] if field and reason else []
    body = build_problem(status=status, slug=slug, title=title, errors=errors)
    if "errors" in body:
        body["detail"] = "; ".join(f"{e['field']}:{e['reason']}" for e in body["errors"])
    return JSONResponse(content=body, status_code=status, media_type=PROBLEM_MEDIA_TYPE)


def register_detection_handlers(app: FastAPI) -> None:
    @app.exception_handler(_UnavailableError)
    async def _unavailable(_r: Request, _e: _UnavailableError) -> JSONResponse:
        return _problem(503, "unavailable", "Detection service is not configured")

    @app.exception_handler(_UnauthenticatedError)
    async def _unauth(_r: Request, _e: _UnauthenticatedError) -> JSONResponse:
        return _problem(401, "unauthenticated", "Authentication required")

    @app.exception_handler(DetectionNotFoundError)
    async def _not_found(_r: Request, _e: DetectionNotFoundError) -> JSONResponse:
        return _problem(404, "not-found", "Not found")

    @app.exception_handler(DetectionAccessDeniedError)
    async def _denied(_r: Request, e: DetectionAccessDeniedError) -> JSONResponse:
        return _problem(403, "forbidden", "Forbidden", "authorization", e.reason)

    @app.exception_handler(DetectionConflictError)
    async def _conflict(_r: Request, e: DetectionConflictError) -> JSONResponse:
        return _problem(409, "conflict", "Conflict", "rule_version", e.reason)

    @app.exception_handler(DetectionValidationError)
    async def _invalid(_r: Request, e: DetectionValidationError) -> JSONResponse:
        return _problem(422, "validation", "Validation failed", e.field, e.reason)


def include_detection(app: FastAPI, prefix: str) -> None:
    """Mount the routes and their problem handlers. The one call ``app.main`` makes."""
    register_detection_handlers(app)
    app.include_router(router, prefix=prefix)


@router.get("/alerts", response_model=AlertPage)
def list_alerts(
    response: Response,
    runtime: Rt,
    principal: Who,
    typology: Annotated[str | None, Query(max_length=32)] = None,
    severity: Annotated[str | None, Query(max_length=8)] = None,
    status: Annotated[str | None, Query(max_length=16)] = None,
    account_id: Annotated[uuid.UUID | None, Query()] = None,
    from_date: Annotated[str | None, Query(max_length=10)] = None,
    to_date: Annotated[str | None, Query(max_length=10)] = None,
    limit: Annotated[int, Query()] = 50,
    cursor: Annotated[str | None, Query(max_length=64)] = None,
) -> AlertPage:
    response.headers["Cache-Control"] = "no-store"
    query = AlertQuery(typology, severity, status, account_id, from_date, to_date, limit, cursor)
    return _run(runtime, lambda s: s.list_alerts(principal, query))


@router.get("/alerts/{alert_id}", response_model=AlertDetailView)
def get_alert(
    alert_id: uuid.UUID, response: Response, runtime: Rt, principal: Who
) -> AlertDetailView:
    response.headers["Cache-Control"] = "no-store"
    return _run(runtime, lambda s: s.get_alert(principal, alert_id))


@router.get("/admin/rules", response_model=list[RuleVersionView])
def list_rules(
    runtime: Rt,
    principal: Who,
    rule_key: Annotated[str | None, Query(max_length=32)] = None,
) -> list[RuleVersionView]:
    return _run(runtime, lambda s: s.list_rules(principal, rule_key))


@router.post("/admin/rules", status_code=201, response_model=RuleVersionView)
def create_rule_version(body: RuleCreateRequest, runtime: Rt, principal: Who) -> RuleVersionView:
    return _run(
        runtime, lambda s: s.create_rule_version(principal, body.rule_key, dict(body.params))
    )


@router.post("/admin/rules/{rule_id}/activate", response_model=RuleVersionView)
def activate_rule_version(rule_id: uuid.UUID, runtime: Rt, principal: Who) -> RuleVersionView:
    return _run(runtime, lambda s: s.activate_rule_version(principal, rule_id))


__all__ = ["configure_detection", "include_detection", "router"]
