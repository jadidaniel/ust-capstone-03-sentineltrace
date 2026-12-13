"""Contract tests for the investigator API.

Every test runs twice: against the mock (ui/mock_api.py) and against the draft real API
(app/api_draft.py, driving the team's InvestigationPipeline with a fake router: no live LLM).
Both must satisfy the same contract. Mock-only behaviour is marked with `mock_only`.
"""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from contract.schemas import CaseDetail, CaseSummary, FilingReceipt, SARDraft, SARSections
from app import api_draft
from app.guardrails.middleware import GatewayState
from ui import mock_api

INV = {"Authorization": "Bearer mock-investigator-1"}  # assigned ACC-9042 only
INV2 = {"Authorization": "Bearer mock-investigator-2"}  # assigned ACC-1177 only
OFF = {"Authorization": "Bearer mock-officer-1"}
CASE = "CASE-ACC-9042"


GROUNDED = (
    "Who: account ACC-9042. What: four cash deposits of $9,800.00 (T001, T002, T003, T004), "
    "totalling $39,200.00. When: 2026-11-02 to 2026-11-05. Where: branch and ATM. "
    "Why: deposits just under the reporting threshold, consistent with structuring."
)


class _FakeRouter:
    claude_model = "claude-sonnet-5-5"

    def chat(self, messages, system=None, max_tokens=1024):
        return SimpleNamespace(text=GROUNDED, provider="claude", model=self.claude_model,
                               fallback_used=False, fallback_reason=None)


def real_client(tmp_path) -> TestClient:
    """The draft real API on the team's pipeline, with a fake router (no live LLM)."""
    app = api_draft.create_app(
        api_draft.ApiConfig.from_env({"SENTINELTRACE_DEV_TOKENS": "1"}),
        router=_FakeRouter(),
        guard_state=GatewayState(audit_path=tmp_path / "audit.jsonl"),
        configure_audit=False,
        provider_probe=lambda: (True, True),
    )
    return TestClient(app)


@pytest.fixture(params=["mock", "real"])
def client(request, tmp_path):
    if request.param == "mock":
        mock_api.reset_state()
        return TestClient(mock_api.app)
    return real_client(tmp_path)


def mock_only(client):
    if "mock_api" not in str(getattr(client.app, "__module__", "")) and client.app.title.endswith("(draft)"):
        pytest.skip("mock-only behaviour")


def investigate(client, **params):
    r = client.post(f"/cases/{CASE}/investigate", headers=INV, params=params)
    assert r.status_code == 200, r.text
    return SARDraft.model_validate(r.json())


# --------------------------------------------------------------------------- auth (control 1)
def test_request_without_token_returns_401(client):
    assert client.get("/cases").status_code == 401


def test_invalid_token_returns_401(client):
    assert client.get("/cases", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_health_needs_no_token(client):
    assert client.get("/health").json()["status"] == "ok"


def test_only_the_mock_reports_simulated(client):
    is_mock = client.app.title != "SentinelTrace AML API (draft)"
    assert client.get("/health").json().get("simulated", False) is is_mock


# --------------------------------------------------------------------------- ReBAC (control 9)
def test_investigator_sees_only_assigned_cases(client):
    cases = [CaseSummary.model_validate(c) for c in client.get("/cases", headers=INV).json()]
    assert [c.account_id for c in cases] == ["ACC-9042"]


def test_cross_account_case_is_hidden(client):
    assert client.get("/cases/CASE-ACC-1177", headers=INV).status_code == 404
    assert client.get(f"/cases/{CASE}", headers=INV2).status_code == 404


def test_officer_sees_every_flagged_case(client):
    accounts = {c["account_id"] for c in client.get("/cases", headers=OFF).json()}
    assert {"ACC-9042", "ACC-1177"} <= accounts


# --------------------------------------------------------------------------- case detail (FR-01)
def test_case_detail_shows_structuring_and_masked_transactions(client):
    case = CaseDetail.model_validate(client.get(f"/cases/{CASE}", headers=INV).json())
    structuring = [f for f in case.findings if f.typology == "structuring"]
    assert structuring and structuring[0].txn_ids == ["T001", "T002", "T003", "T004"]
    assert all(t.account_id == "ACC-9042" for t in case.transactions)


def test_card_numbers_never_leave_the_api(client):
    body = client.get("/cases/CASE-ACC-1177", headers=OFF).text
    assert "4111 1111 1111 1111" not in body
    assert "5555 5555 5555 4444" not in body


# --------------------------------------------------------------------------- draft (FR-05/06/07, controls 20, 23)
def test_draft_is_grounded_labelled_and_needs_hitl(client):
    d = investigate(client)
    assert d.requires_compliance_hitl is True
    assert d.ai_generated is True and d.ai_label
    assert d.grounded and not d.grounding_issues
    assert set(d.cited_txn_ids) >= {"T001", "T002", "T003", "T004"}
    assert d.status == "pending_officer_approval"
    assert d.provider == "claude" and d.fallback_reason is None


def test_simulated_outage_is_labelled_as_fallback(client):
    mock_only(client)
    d = investigate(client, simulate_outage=True)
    assert d.provider == "ollama_fallback"
    assert d.fallback_reason


def test_second_investigation_while_pending_is_refused(client):
    investigate(client)
    assert client.post(f"/cases/{CASE}/investigate", headers=INV).status_code == 409


# --------------------------------------------------------------------------- HITL and filing (FR-06, control 14)
def test_investigator_cannot_decide(client):
    investigate(client)
    r = client.post(f"/cases/{CASE}/decision", headers=INV, json={"action": "approve"})
    assert r.status_code == 403


def test_filing_without_approval_returns_403(client):
    investigate(client)
    assert client.post(f"/cases/{CASE}/file", headers=OFF).status_code == 403


def test_officer_approves_then_files(client):
    investigate(client)
    r = client.post(f"/cases/{CASE}/decision", headers=OFF, json={"action": "approve"})
    assert r.json()["status"] == "approved" and r.json()["decided_by"] == "officer-1"
    receipt = FilingReceipt.model_validate(client.post(f"/cases/{CASE}/file", headers=OFF).json())
    assert receipt.status == "filed"
    assert "AI-generated" in receipt.export_text


def test_rejected_draft_cannot_be_filed(client):
    investigate(client)
    client.post(f"/cases/{CASE}/decision", headers=OFF, json={"action": "reject"})
    assert client.post(f"/cases/{CASE}/file", headers=OFF).status_code == 403


def test_decision_on_decided_draft_returns_409(client):
    investigate(client)
    client.post(f"/cases/{CASE}/decision", headers=OFF, json={"action": "reject"})
    r = client.post(f"/cases/{CASE}/decision", headers=OFF, json={"action": "approve"})
    assert r.status_code == 409


def _edited(**overrides) -> dict:
    base = SARSections(
        who="Account ACC-9042.",
        what="Four deposits of $9,800.00 (T001, T002, T003, T004).",
        when="2026-11-02 to 2026-11-05.",
        where="Branch and ATM.",
        why="Consistent with structuring.",
    ).model_dump()
    base.update(overrides)
    return base


def test_officer_edit_is_saved_and_flagged(client):
    investigate(client)
    r = client.post(f"/cases/{CASE}/decision", headers=OFF, json={"action": "edit", "sections": _edited()})
    d = SARDraft.model_validate(r.json())
    assert d.status == "approved" and d.edited_by_officer


def test_edit_with_fabricated_amount_is_rejected(client):
    investigate(client)
    bad = _edited(what="Four deposits of $95,000.00 (T001, T002, T003, T004).")
    r = client.post(f"/cases/{CASE}/decision", headers=OFF, json={"action": "edit", "sections": bad})
    assert r.status_code == 422 and "95,000.00" in r.json()["detail"]


def test_edit_with_fabricated_txn_id_is_rejected(client):
    investigate(client)
    bad = _edited(what="Deposits of $9,800.00 (T001, T999).")
    r = client.post(f"/cases/{CASE}/decision", headers=OFF, json={"action": "edit", "sections": bad})
    assert r.status_code == 422 and "T999" in r.json()["detail"]


def test_edit_without_sections_is_rejected(client):
    investigate(client)
    r = client.post(f"/cases/{CASE}/decision", headers=OFF, json={"action": "edit"})
    assert r.status_code == 422


# --------------------------------------------------------------------------- audit (FR-08/09)
def test_every_action_is_audited(client):
    investigate(client)
    client.post(f"/cases/{CASE}/decision", headers=OFF, json={"action": "approve"})
    client.post(f"/cases/{CASE}/file", headers=OFF)
    events = client.get(f"/cases/{CASE}/audit", headers=OFF).json()
    actions = [(e["actor"], e["action"]) for e in events]
    assert ("analyst-1", "investigate") in actions
    assert ("officer-1", "decision_approve") in actions
    assert ("officer-1", "file") in actions


def test_denied_filing_is_audited(client):
    investigate(client)
    client.post(f"/cases/{CASE}/file", headers=OFF)
    actions = [e["action"] for e in client.get(f"/cases/{CASE}/audit", headers=OFF).json()]
    assert "file_denied" in actions
