"""Problem responses name the field and the rule and never echo a submitted value (NFR-07)."""

import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.core.errors import FieldError, build_problem, problem_response

SENTINEL = "SENTINEL-VALUE-7731"


class _Amount(BaseModel):
    amount: int
    customer_name: str


def test_build_problem_replaces_value_shaped_reason_with_placeholder() -> None:
    body = build_problem(
        status=422,
        slug="validation",
        title="Validation failed",
        errors=[FieldError(field="customer.name", reason=f"{SENTINEL} Jane Doe")],
    )

    assert body["errors"] == [{"field": "customer.name", "reason": "invalid"}]
    assert body["type"] == "https://sentineltrace.local/problems/validation"
    assert "Jane" not in str(body)
    assert SENTINEL not in str(body)


def test_build_problem_replaces_value_shaped_field_with_placeholder() -> None:
    body = build_problem(
        status=422,
        slug="validation",
        title="Validation failed",
        errors=[FieldError(field=SENTINEL, reason="missing")],
    )

    assert body["errors"] == [{"field": "unknown", "reason": "missing"}]


def test_problem_response_is_problem_json_with_status() -> None:
    response = problem_response(status=409, slug="conflict", title="Conflict")

    assert response.status_code == 409
    assert response.headers["content-type"] == "application/problem+json"
    assert json.loads(response.body) == {
        "type": "https://sentineltrace.local/problems/conflict",
        "title": "Conflict",
        "status": 409,
    }


def test_validation_problem_does_not_echo_submitted_value(app: FastAPI) -> None:
    @app.post("/_test/amount")
    def _accept(payload: _Amount) -> dict[str, int]:
        return {"amount": payload.amount}

    with TestClient(app) as client:
        response = client.post(
            "/_test/amount",
            json={"amount": SENTINEL, "customer_name": SENTINEL},
        )

    assert response.status_code == 422
    assert response.headers["content-type"].startswith("application/problem+json")
    assert SENTINEL not in response.text
    body = response.json()
    assert body["status"] == 422
    fields = {(error["field"], error["reason"]) for error in body["errors"]}
    assert ("amount", "int_parsing") in fields
    assert all(SENTINEL not in str(error) for error in body["errors"])


def test_unknown_route_problem_names_no_request_data(client: TestClient) -> None:
    response = client.get(f"/{SENTINEL}")

    assert response.status_code == 404
    assert response.json() == {
        "type": "https://sentineltrace.local/problems/http-error",
        "title": "Not Found",
        "status": 404,
    }
    assert SENTINEL not in response.text
