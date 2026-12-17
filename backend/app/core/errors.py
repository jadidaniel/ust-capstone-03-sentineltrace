"""RFC 7807 problem details (TECH_SPEC section 3, NFR-07).

A problem names the field and the rule. It never carries a submitted value.
Field names and rule codes must match a fixed identifier shape; anything that
does not is replaced by a placeholder, so a value cannot reach the response by
being passed in as a reason. Field names taken from request input (for example
dictionary keys) are checked by the same shape rule, but no model in S0.1 accepts
free-form keys.
"""

import re
from collections.abc import Mapping, Sequence
from http import HTTPStatus
from typing import Any, Final

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

PROBLEM_TYPE_BASE: Final[str] = "https://sentineltrace.local/problems/"
PROBLEM_MEDIA_TYPE: Final[str] = "application/problem+json"

_FIELD_SHAPE: Final[re.Pattern[str]] = re.compile(
    r"[A-Za-z_][A-Za-z0-9_]{0,63}(?:\.[A-Za-z0-9_]{1,64}){0,7}"
)
_RULE_SHAPE: Final[re.Pattern[str]] = re.compile(r"[a-z][a-z0-9_]{0,63}")
_UNKNOWN_FIELD: Final[str] = "unknown"
_UNKNOWN_RULE: Final[str] = "invalid"


class FieldError(BaseModel):
    """One failed rule on one field."""

    field: str
    reason: str


def _safe(value: str, shape: re.Pattern[str], placeholder: str) -> str:
    return value if shape.fullmatch(value) else placeholder


def build_problem(
    *,
    status: int,
    slug: str,
    title: str,
    errors: Sequence[FieldError] = (),
) -> dict[str, Any]:
    """Build a problem document. ``slug`` and ``title`` are code constants, not request data."""
    body: dict[str, Any] = {
        "type": f"{PROBLEM_TYPE_BASE}{slug}",
        "title": title,
        "status": status,
    }
    if errors:
        body["errors"] = [
            {
                "field": _safe(error.field, _FIELD_SHAPE, _UNKNOWN_FIELD),
                "reason": _safe(error.reason, _RULE_SHAPE, _UNKNOWN_RULE),
            }
            for error in errors
        ]
    return body


def problem_response(
    *,
    status: int,
    slug: str,
    title: str,
    errors: Sequence[FieldError] = (),
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse(
        content=build_problem(status=status, slug=slug, title=title, errors=errors),
        status_code=status,
        media_type=PROBLEM_MEDIA_TYPE,
        headers=dict(headers) if headers else None,
    )


def field_errors_from_validation(exc: RequestValidationError) -> list[FieldError]:
    """Map Pydantic errors to field and rule.

    The ``input`` and ``msg`` keys are dropped on purpose: they can carry the submitted value.
    """
    errors: list[FieldError] = []
    for item in exc.errors():
        location = [str(part) for part in item["loc"]]
        # The first location element is the request part (body, query, path, header).
        field = ".".join(location[1:]) or location[0]
        errors.append(FieldError(field=field, reason=str(item["type"])))
    return errors


def _phrase(status: int) -> str:
    try:
        return HTTPStatus(status).phrase
    except ValueError:
        return "Error"


def register_problem_handlers(app: FastAPI) -> None:
    """Route validation and HTTP errors through the problem builder."""

    @app.exception_handler(RequestValidationError)
    async def _validation_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
        return problem_response(
            status=422,
            slug="validation",
            title="Validation failed",
            errors=field_errors_from_validation(exc),
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_handler(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        # exc.detail is not used: it can echo request data.
        # Only Retry-After is forwarded from exc.headers (set by code, e.g. the rate limiter).
        retry_after = (exc.headers or {}).get("Retry-After")
        return problem_response(
            status=exc.status_code,
            slug="http-error",
            title=_phrase(exc.status_code),
            headers={"Retry-After": retry_after} if retry_after else None,
        )
