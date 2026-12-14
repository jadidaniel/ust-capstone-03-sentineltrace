"""FR-06 / FR-08 API: auth (#1), HITL filing gate (#14), erase (#11), grounded edits, audit spans.

Offline: a fake router stands in for the model; data is the seeded synthetic ledger (ACC-9042).
"""

import time
from types import SimpleNamespace

import jwt
import pytest
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app.agents import InvestigationPipeline
from app.api import create_app, issue_token
from app.audit import configure_tracing, reset_tracing
from app.guardrails.middleware import GatewayState

SECRET = "test-secret-at-least-32-chars-long-ok"
ANALYST, OFFICER = "analyst-1", "officer-1"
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


@pytest.fixture
def client(tmp_path):
    pipeline = InvestigationPipeline(
        router=FakeRouter(),
        officers=frozenset({OFFICER}),
        guard_state=GatewayState(audit_path=tmp_path / "audit.jsonl"),
    )
    app = create_app(secret=SECRET, officers=frozenset({OFFICER}), pipeline=pipeline, mock_issuer=True)
    return TestClient(app)


def auth(user: str, role: str, secret: str = SECRET) -> dict[str, str]:
    return {"Authorization": f"Bearer {issue_token(secret, user, role)}"}


def draft(client, user=ANALYST) -> dict:
    response = client.post("/cases", json={"account_id": "ACC-9042"}, headers=auth(user, "analyst"))
    assert response.status_code == 201, response.text
    return response.json()


# ------------------------------------------------------------------ auth (#1)
def test_health_is_open_but_everything_else_needs_a_token(client):
    assert client.get("/health").json() == {"status": "ok"}
    for method, path in [("get", "/findings"), ("get", "/cases"), ("post", "/cases/x/approve")]:
        assert getattr(client, method)(path).status_code == 401


def test_bad_expired_and_wrongly_signed_tokens_are_401(client):
    expired = jwt.encode({"sub": "a", "role": "analyst", "exp": int(time.time()) - 5}, SECRET, algorithm="HS256")
    wrong_key = issue_token("another-secret-also-32-chars-long!!", "a", "analyst")
    bad_role = jwt.encode({"sub": "a", "role": "root", "exp": int(time.time()) + 60}, SECRET, algorithm="HS256")
    none_alg = jwt.encode({"sub": "a", "role": "analyst", "exp": int(time.time()) + 60}, None, algorithm="none")
    for token in (expired, wrong_key, bad_role, none_alg, "garbage"):
        assert client.get("/findings", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_secret_is_required_and_mock_issuer_is_opt_in(tmp_path):
    with pytest.raises(RuntimeError, match="API_TOKEN_SECRET"):
        create_app(secret="short", pipeline=object())
    closed = TestClient(create_app(secret=SECRET, pipeline=object(), mock_issuer=False))
    assert closed.post("/auth/mock-token", json={"user_id": "a", "role": "analyst"}).status_code == 404


def test_mock_issuer_token_works(client):
    token = client.post("/auth/mock-token", json={"user_id": ANALYST, "role": "analyst"}).json()["access_token"]
    assert client.get("/findings", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    assert client.post("/auth/mock-token", json={"user_id": "a b", "role": "analyst"}).status_code == 422


# ------------------------------------------------------------------ ledger views
def test_findings_screening_and_transactions_are_served_masked(client):
    headers = auth(ANALYST, "analyst")
    findings = client.get("/findings", headers=headers).json()
    assert any(f["account_id"] == "ACC-9042" and f["typology"] == "structuring" for f in findings)
    screening = client.get("/screening", headers=headers).json()
    assert len(screening) == 8 and {h["match_type"] for h in screening} == {"exact", "near"}
    blob = str(client.get("/transactions", headers=headers).json())
    assert "4111 1111 1111 1111" not in blob and "5555 5555 5555 4444" not in blob


# ------------------------------------------------------------------ draft (FR-10) and HITL flag
def test_create_case_returns_grounded_hitl_draft(client):
    case = draft(client)
    payload = case["payload"]
    assert payload["requires_compliance_hitl"] is True and payload["ai_generated"] is True
    assert payload["status"] == "pending_officer_approval"
    assert payload["cited_txn_ids"] == ["T001", "T002", "T003", "T004"]
    assert case["filed"] is False and case["submitted_to_regulator"] is False


def test_unflagged_account_and_bad_account_id(client):
    headers = auth(ANALYST, "analyst")
    assert client.post("/cases", json={"account_id": "ACC-8821"}, headers=headers).status_code == 400
    assert client.post("/cases", json={"account_id": "x; drop"}, headers=headers).status_code == 422


# ------------------------------------------------------------------ review roles (#14)
@pytest.mark.parametrize("action", ["approve", "reject"])
def test_analyst_cannot_review(client, action):
    case = draft(client)
    response = client.post(f"/cases/{case['case_id']}/{action}", headers=auth(ANALYST, "analyst"))
    assert response.status_code == 403


def test_analyst_cannot_edit(client):
    case = draft(client)
    response = client.post(
        f"/cases/{case['case_id']}/edit", json={"narrative": NARRATIVE}, headers=auth(ANALYST, "analyst")
    )
    assert response.status_code == 403


def test_unlisted_officer_role_cannot_approve(client):
    case = draft(client)
    response = client.post(f"/cases/{case['case_id']}/approve", headers=auth("intruder", "officer"))
    assert response.status_code == 403


def test_officer_cannot_approve_a_draft_they_drafted(tmp_path):
    pipeline = InvestigationPipeline(
        router=FakeRouter(),
        officers=frozenset({OFFICER}),
        guard_state=GatewayState(audit_path=tmp_path / "a.jsonl"),
    )
    client = TestClient(create_app(secret=SECRET, officers=frozenset({OFFICER}), pipeline=pipeline))
    case = client.post("/cases", json={"account_id": "ACC-9042"}, headers=auth(OFFICER, "officer")).json()
    response = client.post(f"/cases/{case['case_id']}/approve", headers=auth(OFFICER, "officer"))
    assert response.status_code == 403 and "own SAR" in response.json()["detail"]


def test_officer_approves_then_second_decision_conflicts(client):
    case_id = draft(client)["case_id"]
    approved = client.post(f"/cases/{case_id}/approve", headers=auth(OFFICER, "officer")).json()
    assert approved["payload"]["status"] == "approved" and approved["payload"]["approved_by"] == OFFICER
    assert approved["payload"]["requires_compliance_hitl"] is True
    again = client.post(f"/cases/{case_id}/reject", headers=auth(OFFICER, "officer"))
    assert again.status_code == 409


def test_reject_blocks_filing_and_export(client):
    case_id = draft(client)["case_id"]
    client.post(f"/cases/{case_id}/reject", headers=auth(OFFICER, "officer"))
    assert client.post(f"/cases/{case_id}/file", headers=auth(OFFICER, "officer")).status_code == 403
    assert client.get(f"/cases/{case_id}/export", headers=auth(OFFICER, "officer")).status_code == 403


# ------------------------------------------------------------------ officer edit (grounded)
def test_officer_edit_is_regrounded(client):
    case_id = draft(client)["case_id"]
    headers = auth(OFFICER, "officer")
    ok = client.post(f"/cases/{case_id}/edit", json={"narrative": NARRATIVE + " Reviewed."}, headers=headers)
    assert ok.status_code == 200 and ok.json()["payload"]["status"] == "pending_officer_approval"
    for bad in (NARRATIVE + " See T999.", NARRATIVE.replace("$39,200.00", "$41,500.00")):
        assert client.post(f"/cases/{case_id}/edit", json={"narrative": bad}, headers=headers).status_code == 400


# ------------------------------------------------------------------ filing gate (FR-06)
def test_filing_without_officer_approval_is_403(client):
    case_id = draft(client)["case_id"]
    assert client.post(f"/cases/{case_id}/file", headers=auth(OFFICER, "officer")).status_code == 403
    assert client.post(f"/cases/{case_id}/file", headers=auth(ANALYST, "analyst")).status_code == 403


def test_filing_after_approval_is_internal_only_and_once(client):
    case_id = draft(client)["case_id"]
    officer = auth(OFFICER, "officer")
    client.post(f"/cases/{case_id}/approve", headers=officer)
    assert client.post(f"/cases/{case_id}/file", headers=auth(ANALYST, "analyst")).status_code == 403
    filed = client.post(f"/cases/{case_id}/file", headers=officer)
    assert filed.status_code == 200
    body = filed.json()
    assert body["filed"] is True and body["filed_by"] == OFFICER and body["submitted_to_regulator"] is False
    assert client.post(f"/cases/{case_id}/file", headers=officer).status_code == 409
    exported = client.get(f"/cases/{case_id}/export", headers=officer).json()["text"]
    assert "Approved by: officer-1" in exported and "AI-generated" in exported


# ------------------------------------------------------------------ visibility and erase (#11)
def test_analyst_sees_only_own_cases(client):
    case_id = draft(client, user="analyst-1")["case_id"]
    other = auth("analyst-2", "analyst")
    assert client.get(f"/cases/{case_id}", headers=other).status_code == 404
    assert client.get("/cases", headers=other).json() == []
    assert len(client.get("/cases", headers=auth("analyst-1", "analyst")).json()) == 1
    assert len(client.get("/cases", headers=auth(OFFICER, "officer")).json()) == 1


def test_erase_route_clears_the_case_and_needs_an_officer(client):
    case_id = draft(client)["case_id"]
    assert client.delete(f"/cases/{case_id}", headers=auth(ANALYST, "analyst")).status_code == 403
    assert client.delete(f"/cases/{case_id}", headers=auth(OFFICER, "officer")).json()["status"] == "erased"
    assert client.get(f"/cases/{case_id}", headers=auth(OFFICER, "officer")).status_code == 404
    assert client.delete(f"/cases/{case_id}", headers=auth(OFFICER, "officer")).status_code == 404


# ------------------------------------------------------------------ audit (FR-09, #24)
def test_filing_and_erase_are_audited(client):
    exporter = InMemorySpanExporter()
    configure_tracing(exporter, simple=True)
    try:
        case_id = draft(client)["case_id"]
        officer = auth(OFFICER, "officer")
        client.post(f"/cases/{case_id}/approve", headers=officer)
        client.post(f"/cases/{case_id}/file", headers=officer)
        client.delete(f"/cases/{case_id}", headers=officer)
        spans = {s.name: s for s in exporter.get_finished_spans()}
    finally:
        reset_tracing()
    for name in ("sar.review", "sar.file", "case.erase"):
        assert spans[name].attributes["case.id"] == case_id and spans[name].attributes["actor.id"] == OFFICER


# ------------------------------------------------------------------ FR-02 timestamps
def test_findings_carry_ledger_timestamps(client):
    findings = client.get("/findings", headers=auth(ANALYST, "analyst")).json()
    structuring = next(f for f in findings if f["account_id"] == "ACC-9042" and f["typology"] == "structuring")
    assert len(structuring["timestamps"]) == len(structuring["txn_ids"])
    assert structuring["first_timestamp"] == "2026-11-02" == min(structuring["timestamps"])
    assert structuring["last_timestamp"] == max(structuring["timestamps"])
    assert all(f["timestamps"] and f["first_timestamp"] for f in findings)


# ------------------------------------------------------------------ FR-09 audit trail
def test_case_audit_trail_lists_events_for_owner_and_officer(client):
    case = draft(client)
    client.post(f"/cases/{case['case_id']}/approve", headers=auth(OFFICER, "officer"))
    for who in (auth(ANALYST, "analyst"), auth(OFFICER, "officer")):
        response = client.get(f"/cases/{case['case_id']}/audit", headers=who)
        assert response.status_code == 200
        events = response.json()
        assert {"pipeline.investigate", "sar.draft", "sar.review"} <= {e["action"] for e in events}
        for e in events:
            assert set(e) == {"action", "actor_id", "timestamp", "status"}
            assert e["status"] in ("ok", "error") and e["timestamp"].endswith("+00:00")
        assert any(e["actor_id"] == ANALYST for e in events)
    assert any(e["actor_id"] == OFFICER for e in events)
    assert NARRATIVE[:30] not in str(events)


def test_case_audit_trail_access_rules(client):
    case = draft(client)
    path = f"/cases/{case['case_id']}/audit"
    assert client.get(path).status_code == 401
    assert client.get(path, headers=auth("analyst-2", "analyst")).status_code == 404
    assert client.get("/cases/nope/audit", headers=auth(OFFICER, "officer")).status_code == 404
