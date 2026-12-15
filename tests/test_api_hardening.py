"""PRD v1.1 API hardening: account assignment (P09), route rate limit (P02), security headers, GET /guardrails."""

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.agents import InvestigationPipeline
from app.api import SECURITY_HEADERS, create_app, issue_token
from app.guardrails.l3_rag import AccountAssignments
from app.guardrails.middleware import GatewayState

SECRET = "test-secret-at-least-32-chars-long-ok"
OFFICER = "officer-1"
NARRATIVE = (
    "Who: account ACC-9042 held by the customer. "
    "What: four cash deposits of $9,800.00 (T001, T002, T003, T004) totalling $39,200.00, "
    "consistent with structuring. When: 2026-11-02 to 2026-11-05. Where: branch and ATM. "
    "Why: the repeated deposits sit just under the reporting threshold."
)


class FakeRouter:
    claude_model = "claude-sonnet-5-gama"

    def chat(self, messages, system=None, max_tokens=1024):
        return SimpleNamespace(text=NARRATIVE, provider="claude", fallback_used=False, fallback_reason=None)


def make_client(tmp_path, **kwargs) -> TestClient:
    pipeline = InvestigationPipeline(
        router=FakeRouter(),
        officers=frozenset({OFFICER}),
        guard_state=GatewayState(audit_path=tmp_path / "audit.jsonl"),
    )
    app = create_app(secret=SECRET, officers=frozenset({OFFICER}), pipeline=pipeline, mock_issuer=True, **kwargs)
    return TestClient(app)


def auth(user: str, role: str = "analyst") -> dict[str, str]:
    return {"Authorization": f"Bearer {issue_token(SECRET, user, role)}"}


def accounts(client, path: str, user: str, role: str = "analyst") -> set[str]:
    response = client.get(path, headers=auth(user, role))
    assert response.status_code == 200
    return {row["account_id"] for row in response.json()}


def draft(client, user: str, account: str = "ACC-9042"):
    return client.post("/cases", json={"account_id": account}, headers=auth(user))


@pytest.fixture
def assigned(tmp_path):
    return make_client(tmp_path, assignments=AccountAssignments.from_dict({"analyst-1": ["ACC-9042"]}))


# ------------------------------------------------------------------ account assignment
def test_assigned_analyst_sees_only_their_account(assigned):
    for path in ("/findings", "/screening", "/transactions"):
        assert accounts(assigned, path, "analyst-1") <= {"ACC-9042"}
    assert accounts(assigned, "/findings", "analyst-1") == {"ACC-9042"}
    assert draft(assigned, "analyst-1").status_code == 201


def test_unlisted_analyst_is_denied_by_default(assigned):
    for path in ("/findings", "/screening", "/transactions"):
        assert assigned.get(path, headers=auth("analyst-2")).json() == []
    response = draft(assigned, "analyst-2")
    assert response.status_code == 403
    assert "not assigned" in response.json()["detail"]


def test_officer_sees_all_accounts(assigned):
    assert len(accounts(assigned, "/transactions", OFFICER, "officer")) == 5


def test_no_assignments_means_all_accounts_visible(tmp_path):
    client = make_client(tmp_path)
    assert len(accounts(client, "/transactions", "analyst-9")) == 5
    assert draft(client, "analyst-9").status_code == 201


def test_assignments_load_from_env_file(tmp_path, monkeypatch):
    path = tmp_path / "assign.json"
    path.write_text(json.dumps({"analyst-1": ["ACC-9042"]}), encoding="utf-8")
    monkeypatch.setenv("ACCOUNT_ASSIGNMENTS_FILE", str(path))
    client = make_client(tmp_path)
    assert accounts(client, "/transactions", "analyst-1") == {"ACC-9042"}
    assert client.get("/transactions", headers=auth("analyst-2")).json() == []


def test_denied_draft_writes_access_denied_span(tmp_path):
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    from app.audit import configure_tracing, reset_tracing

    exporter = InMemorySpanExporter()
    configure_tracing(exporter, simple=True)
    try:
        client = make_client(tmp_path, assignments=AccountAssignments.from_dict({}))
        assert draft(client, "analyst-2").status_code == 403
        spans = [s for s in exporter.get_finished_spans() if s.name == "access.denied"]
    finally:
        reset_tracing()
    assert len(spans) == 1
    assert spans[0].attributes["control"] == "P09"


def test_example_assignment_file_loads():
    data = AccountAssignments.from_json("data/account_assignments.example.json")
    assert data.is_assigned("analyst-1", "ACC-9042")
    assert not data.is_assigned("analyst-1", "ACC-3305")


# ------------------------------------------------------------------ rate limit
def test_draft_rate_limit_is_per_user(tmp_path):
    client = make_client(tmp_path, rate_limit_per_min=2)
    assert draft(client, "analyst-1").status_code == 201
    assert draft(client, "analyst-1").status_code == 201
    blocked = draft(client, "analyst-1")
    assert blocked.status_code == 429
    assert blocked.headers["Retry-After"] == "60"
    assert draft(client, "analyst-2").status_code == 201


def test_onboarding_rate_limit(tmp_path):
    client = make_client(tmp_path, rate_limit_per_min=1)
    data = {"full_name": "Test Person"}
    assert client.post("/onboarding/screen", data=data, headers=auth("analyst-1")).status_code == 201
    assert client.post("/onboarding/screen", data=data, headers=auth("analyst-1")).status_code == 429


def test_get_routes_are_never_limited(tmp_path):
    client = make_client(tmp_path, rate_limit_per_min=1)
    for _ in range(5):
        assert client.get("/findings", headers=auth("analyst-1")).status_code == 200
        assert client.get("/cases", headers=auth("analyst-1")).status_code == 200


# ------------------------------------------------------------------ headers
def test_security_headers_on_ok_and_error_responses(tmp_path):
    client = make_client(tmp_path)
    for response in (client.get("/health"), client.get("/findings")):
        for name, value in SECURITY_HEADERS.items():
            assert response.headers[name] == value
    assert client.get("/findings").status_code == 401


# ------------------------------------------------------------------ GET /guardrails
def test_guardrails_requires_a_token(tmp_path):
    assert make_client(tmp_path).get("/guardrails").status_code == 401


def test_guardrails_lists_controls_and_status(tmp_path):
    client = make_client(tmp_path)
    response = client.get("/guardrails", headers=auth("analyst-1"))
    assert response.status_code == 200
    body = response.json()
    assert [c["id"] for c in body["controls"]] == [f"P{n:02d}" for n in range(1, 25)]
    assert all(c["enforced_by"] for c in body["controls"])
    assert {c["control"] for c in body["startup"]["checks"]} == {"P03", "P15"}
    assert body["account_assignment"].startswith("not configured")
    assert body["rate_limit_per_min"] == 10
    assert SECRET not in response.text
