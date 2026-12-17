"""HTTP routes of the sar module (TECH_SPEC section 3.1).

The router is mounted under ``/api/v1`` by ``app.main``. It needs a ``SarRuntime`` on
``app.state.sar_runtime`` (see ``configure_sar``). Without one, every route answers 503, and a
request the runtime cannot authenticate gets 401: the module fails closed.

Errors are RFC 7807 problems naming a field and a rule, never a value. An access refusal
commits the ``access.denied`` audit event before answering 403.
"""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import Callable
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, FastAPI, Header, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.core.errors import PROBLEM_MEDIA_TYPE, FieldError, build_problem
from app.modules.sar.schemas.errors import (
    SarAccessDeniedError,
    SarConflictError,
    SarGoneError,
    SarNotFoundError,
    SarPreconditionRequiredError,
    SarStaleError,
    SarValidationError,
    etag_for,
)
from app.modules.sar.schemas.ports import Principal, SarOperations, SarRuntime
from app.modules.sar.schemas.views import (
    ApprovalRequest,
    DraftView,
    EditRequest,
    GuidancePanelView,
    JobView,
    LegalHoldRequest,
    VersionView,
)

router = APIRouter(tags=["sar"])


def configure_sar(app: FastAPI, runtime: SarRuntime) -> None:
    """Attach the runtime. Called by the composition root (and by tests)."""
    app.state.sar_runtime = runtime


class _UnavailableError(Exception):
    pass


class _UnauthenticatedError(Exception):
    pass


def _runtime(request: Request) -> SarRuntime:
    runtime = getattr(request.app.state, "sar_runtime", None)
    if runtime is None:
        raise _UnavailableError
    return runtime


def _principal(request: Request, runtime: Annotated[SarRuntime, Depends(_runtime)]) -> Principal:
    principal = runtime.authenticate(request)
    if principal is None:
        raise _UnauthenticatedError
    return principal


Rt = Annotated[SarRuntime, Depends(_runtime)]
Who = Annotated[Principal, Depends(_principal)]


def _run[T](runtime: SarRuntime, principal: Principal, action: Callable[[SarOperations], T]) -> T:
    """One unit of work: commit on success, roll back on error, commit a denial's audit event."""
    session = runtime.session_factory()
    try:
        service = runtime.service_factory(session)
        try:
            result = action(service)
        except SarAccessDeniedError:
            session.commit()
            raise
        session.commit()
        return result
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _respond(
    status: int, slug: str, title: str, errors: list[FieldError] | None = None
) -> JSONResponse:
    """A problem document plus a ``detail`` of ``field:reason`` codes for the UI (no values)."""
    body = build_problem(status=status, slug=slug, title=title, errors=errors or [])
    if "errors" in body:
        body["detail"] = "; ".join(f"{e['field']}:{e['reason']}" for e in body["errors"])
    return JSONResponse(content=body, status_code=status, media_type=PROBLEM_MEDIA_TYPE)


def _problem(
    status: int, slug: str, title: str, field: str | None = None, reason: str | None = None
) -> JSONResponse:
    errors = [FieldError(field=field, reason=reason)] if field and reason else []
    return _respond(status, slug, title, errors)


def register_sar_handlers(app: FastAPI) -> None:
    @app.exception_handler(_UnavailableError)
    async def _unavailable(_r: Request, _e: _UnavailableError) -> JSONResponse:
        return _problem(503, "unavailable", "SAR service is not configured")

    @app.exception_handler(_UnauthenticatedError)
    async def _unauth(_r: Request, _e: _UnauthenticatedError) -> JSONResponse:
        return _problem(401, "unauthenticated", "Authentication required")

    @app.exception_handler(SarNotFoundError)
    async def _not_found(_r: Request, _e: SarNotFoundError) -> JSONResponse:
        return _problem(404, "not-found", "Not found")

    @app.exception_handler(SarAccessDeniedError)
    async def _denied(_r: Request, e: SarAccessDeniedError) -> JSONResponse:
        return _problem(403, "forbidden", "Forbidden", "authorization", e.reason)

    @app.exception_handler(SarConflictError)
    async def _conflict(_r: Request, e: SarConflictError) -> JSONResponse:
        return _problem(409, "conflict", "Conflict", "draft", e.reason)

    @app.exception_handler(SarGoneError)
    async def _gone(_r: Request, _e: SarGoneError) -> JSONResponse:
        return _problem(410, "gone", "Gone")

    @app.exception_handler(SarStaleError)
    async def _stale(_r: Request, _e: SarStaleError) -> JSONResponse:
        return _problem(412, "precondition-failed", "Precondition failed", "if_match", "stale")

    @app.exception_handler(SarPreconditionRequiredError)
    async def _required(_r: Request, _e: SarPreconditionRequiredError) -> JSONResponse:
        return _problem(428, "precondition-required", "If-Match required", "if_match", "required")

    @app.exception_handler(SarValidationError)
    async def _invalid(_r: Request, e: SarValidationError) -> JSONResponse:
        errors = [FieldError(field=e.field, reason=e.reason)]
        errors += [
            FieldError(field=f"missing.{name}", reason="section_missing") for name in e.missing
        ]
        return _respond(422, "validation", "Validation failed", errors)


# Handlers are registered on the router's app when it is included; see ``include_sar``.
def include_sar(app: FastAPI, prefix: str) -> None:
    """Mount the routes and their problem handlers. The one call ``app.main`` makes."""
    register_sar_handlers(app)
    app.include_router(router, prefix=prefix)


class CaseSarListing(BaseModel):
    drafts: list[DraftView]
    jobs: list[JobView]


@router.post("/cases/{case_id}/sar-drafts", status_code=202, response_model=JobView)
def start_drafting(
    case_id: uuid.UUID,
    request: Request,
    response: Response,
    runtime: Rt,
    principal: Who,
    idempotency_key: Annotated[str | None, Header(max_length=128)] = None,
) -> JobView:
    job, created = _run(
        runtime, principal, lambda s: s.start_drafting(principal, case_id, idempotency_key)
    )
    if created:
        # The job row is durable. If the hand-off fails it stays queued and the reaper
        # (``requeue_stale_jobs``) delivers it again, so the 202 is still honest.
        with contextlib.suppress(Exception):
            runtime.queue.enqueue(principal.tenant_id, job.id)
    response.headers["Location"] = f"{request.url.path.split('/cases/')[0]}/sar-jobs/{job.id}"
    return job


@router.get("/cases/{case_id}/guidance", response_model=GuidancePanelView)
def get_case_guidance(
    case_id: uuid.UUID, response: Response, runtime: Rt, principal: Who
) -> GuidancePanelView:
    """Public guidance passages for the case's typologies. Retrieval only; no model call."""
    response.headers["Cache-Control"] = "no-store"
    return _run(runtime, principal, lambda s: s.get_guidance(principal, case_id))


@router.get("/sar-jobs/{job_id}", response_model=JobView)
def get_job(job_id: uuid.UUID, runtime: Rt, principal: Who) -> JobView:
    return _run(runtime, principal, lambda s: s.get_job(principal, job_id))


@router.get("/cases/{case_id}/sar-drafts", response_model=CaseSarListing)
def list_case_drafts(case_id: uuid.UUID, runtime: Rt, principal: Who) -> CaseSarListing:
    drafts, jobs = _run(runtime, principal, lambda s: s.list_for_case(principal, case_id))
    return CaseSarListing(drafts=drafts, jobs=jobs)


def _with_etag(view: DraftView, response: Response) -> DraftView:
    response.headers["ETag"] = etag_for(view.current_version_no)
    response.headers["Cache-Control"] = "no-store"
    return view


@router.get("/sar-drafts/{draft_id}", response_model=DraftView)
def get_draft(draft_id: uuid.UUID, response: Response, runtime: Rt, principal: Who) -> DraftView:
    return _with_etag(
        _run(runtime, principal, lambda s: s.get_draft(principal, draft_id)), response
    )


@router.get("/sar-drafts/{draft_id}/versions", response_model=list[VersionView])
def list_versions(draft_id: uuid.UUID, runtime: Rt, principal: Who) -> list[VersionView]:
    return _run(runtime, principal, lambda s: s.list_versions(principal, draft_id))


@router.post("/sar-drafts/{draft_id}/versions", status_code=201, response_model=DraftView)
def edit_draft(
    draft_id: uuid.UUID,
    body: EditRequest,
    response: Response,
    runtime: Rt,
    principal: Who,
    if_match: Annotated[str | None, Header()] = None,
) -> DraftView:
    view = _run(runtime, principal, lambda s: s.edit(principal, draft_id, body.narrative, if_match))
    return _with_etag(view, response)


@router.post("/sar-drafts/{draft_id}/approvals", status_code=201, response_model=DraftView)
def decide(
    draft_id: uuid.UUID, body: ApprovalRequest, response: Response, runtime: Rt, principal: Who
) -> DraftView:
    view = _run(runtime, principal, lambda s: s.decide(principal, draft_id, body.decision))
    return _with_etag(view, response)


@router.post("/sar-drafts/{draft_id}/filing-records", status_code=201, response_model=DraftView)
def record_filing_decision(
    draft_id: uuid.UUID, response: Response, runtime: Rt, principal: Who
) -> DraftView:
    view = _run(runtime, principal, lambda s: s.file_internally(principal, draft_id))
    return _with_etag(view, response)


@router.get("/sar-drafts/{draft_id}/export")
def export_draft(
    draft_id: uuid.UUID,
    runtime: Rt,
    principal: Who,
    format: Annotated[Literal["pdf", "json"], Query()] = "json",
) -> Response:
    file = _run(runtime, principal, lambda s: s.export(principal, draft_id, format))
    return Response(
        content=file.body,
        media_type=file.media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{file.filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.put("/sar-drafts/{draft_id}/legal-hold", response_model=DraftView)
def legal_hold(
    draft_id: uuid.UUID, body: LegalHoldRequest, response: Response, runtime: Rt, principal: Who
) -> DraftView:
    view = _run(runtime, principal, lambda s: s.set_legal_hold(principal, draft_id, body.held))
    return _with_etag(view, response)


@router.delete("/sar-drafts/{draft_id}", status_code=204)
def erase_draft(draft_id: uuid.UUID, runtime: Rt, principal: Who) -> Response:
    _run(runtime, principal, lambda s: s.erase(principal, draft_id))
    return Response(status_code=204)


__all__ = ["configure_sar", "include_sar", "router"]
