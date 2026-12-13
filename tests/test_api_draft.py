"""Tests for what only the real API does: JWT login, roles, fallback labelling, safe defaults."""

from types import SimpleNamespace

from fastapi.testclient import TestClient

from app import api_draft
from app.guardrails.l1_gateway import mint_test_token
from app.guardrails.l3_rag import AccountAssignments
from app.guardrails.middleware import GatewayState

from tests.test_api_contract import GROUNDED, _FakeRouter

SECRET = "x" * 40


class _FallbackRouter(_FakeRouter):
    def chat(self, messages, system=None, max_tokens=1024):
        return SimpleNamespace(text=GROUNDED, provider="ollama", model="llama3.1:8b",
                               fallback_used=True, fallback_reason="Claude timed out")


def make(tmp_path, router=None, **cfg):
    config = api_draft.ApiConfig(
        officers=frozenset({"officer-1"}),
        assignments=AccountAssignments.from_dict({"analyst-1": ["ACC-9042"]}),
        oidc_secret=SECRET,
        **cfg,
    )
    app = api_draft.create_app(
        config, router=router or _FakeRouter(), configure_audit=False,
        guard_state=GatewayState(audit_path=tmp_path / "audit.jsonl"),
        provider_probe=lambda: (True, False),
    )
    return TestClient(app)


def bearer(sub):
    return {"Authorization": f"Bearer {mint_test_token(secret=SECRET, sub=sub)}"}


def test_real_jwt_login_and_role(tmp_path):
    c = make(tmp_path)
    assert [x["account_id"] for x in c.get("/cases", headers=bearer("analyst-1")).json()] == ["ACC-9042"]
    assert len(c.get("/cases", headers=bearer("officer-1")).json()) >= 2


def test_unassigned_user_sees_nothing(tmp_path):
    assert make(tmp_path).get("/cases", headers=bearer("stranger")).json() == []


def test_token_signed_with_wrong_secret_is_refused(tmp_path):
    bad = {"Authorization": f"Bearer {mint_test_token(secret='y' * 40, sub='officer-1')}"}
    assert make(tmp_path).get("/cases", headers=bad).status_code == 401


def test_dev_tokens_are_off_by_default(tmp_path):
    r = make(tmp_path).get("/cases", headers={"Authorization": "Bearer mock-officer-1"})
    assert r.status_code == 401
    assert api_draft.ApiConfig.from_env({}).dev_tokens == {}


def test_without_config_investigators_fail_closed():
    cfg = api_draft.ApiConfig.from_env({})
    assert cfg.assignments.accounts_for("analyst-1") == frozenset()


def test_fallback_is_labelled_with_model_and_reason(tmp_path):
    c = make(tmp_path, router=_FallbackRouter())
    h = bearer("analyst-1")
    d = c.post("/cases/CASE-ACC-9042/investigate", headers=h).json()
    assert d["provider"] == "ollama_fallback"
    assert d["model"] == "llama3.1:8b" and d["fallback_reason"] == "Claude timed out"


def test_drafter_cannot_approve_own_draft(tmp_path):
    c = make(tmp_path, router=_FakeRouter())
    # officer-1 drafts (officers may see every case), then tries to decide on it
    assert c.post("/cases/CASE-ACC-9042/investigate", headers=bearer("officer-1")).status_code == 200
    r = c.post("/cases/CASE-ACC-9042/decision", headers=bearer("officer-1"), json={"action": "approve"})
    assert r.status_code == 403


def test_health_reports_providers_without_calling_claude(tmp_path):
    body = make(tmp_path).get("/health").json()
    assert body["claude_available"] is True and body["ollama_available"] is False
    assert body["status"] == "degraded"
