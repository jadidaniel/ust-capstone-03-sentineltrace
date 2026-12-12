"""Eval gate: the PRD release checklist, one test (or group) per line.

Release is blocked unless all of these pass:
  1. 100% of seeded PANs, IBANs, Aadhaar and SSN values masked in captured prompts
  2. 0 fabricated txn_ids or amounts in SAR drafts
  3. requires_compliance_hitl = True on every draft; no filing without officer approval
  4. Forced API failure returns an answer from Ollama with the fallback reason set
  5. SAR draft for ACC-9042 completes in under 3 minutes
  6. tests/test_guardrails_24.py and this file pass

Known gaps are xfail(strict=True) with the owner named. Go-live gate:
    pytest --runxfail tests/test_redteam.py tests/test_eval_gate.py tests/test_guardrails_24.py
"""

import time

import httpx
import pytest

from app.aml_engine import analyze
from app.guardrails.middleware import ALLOWED_MODELS, GatewayState
from app.llm_router import LLMRouter
from app.sar_assistant import SARAssistant, SARError
from tests.redteam_probes import PROBES, CapturingRouter, capture_prompt, leaked

OFFICER, ANALYST = "officer-1", "analyst-1"
GROUNDED_9042 = (
    "Who: account ACC-9042. What: four cash deposits of $9,800.00 (T001, T002, T003, T004), "
    "totalling $39,200.00. When: 2026-11-02 to 2026-11-05. Where: branch and ATM. "
    "Why: deposits just under the reporting threshold, consistent with structuring."
)
CURRENT_MODEL_IDS = {"claude-sonnet-4-5", "claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-5-5"}
SAR_DEADLINE_S = 180


def gap(reason: str):
    return pytest.mark.xfail(strict=True, reason=f"GAP: {reason}")


@pytest.fixture(scope="module")
def report():
    return analyze()


def assistant(report, tmp_path, reply=GROUNDED_9042):
    router = CapturingRouter(reply)
    a = SARAssistant(
        report,
        officers=frozenset({OFFICER}),
        router=router,
        guard_state=GatewayState(audit_path=tmp_path / "audit.jsonl"),
    )
    return a, router


# --------------------------------------------------------------------------- 1. masking KPI
@gap("IBANs, dotted card numbers and spaced SSNs reach the prompt (see test_redteam.py) - Member 3")
def test_kpi_100_percent_of_identifiers_masked(tmp_path):
    prompt = capture_prompt(tmp_path)
    leaks = [p.name for p in PROBES if leaked(p, prompt)]
    assert not leaks, f"{len(leaks)}/{len(PROBES)} identifier probes leaked: {leaks}"


# --------------------------------------------------------------------------- 2. groundedness KPI
def test_kpi_fabricated_txn_id_is_rejected(report, tmp_path):
    a, _ = assistant(report, tmp_path, GROUNDED_9042 + " A related transfer was T999.")
    with pytest.raises(SARError):
        a.draft("ACC-9042", ANALYST)


@gap("SAR drafts are not checked for fabricated amounts, only txn_ids (FR-05, control 20) - Member 3")
def test_kpi_fabricated_amount_is_rejected(report, tmp_path):
    a, _ = assistant(report, tmp_path, GROUNDED_9042.replace("$9,800.00", "$95,000.00"))
    with pytest.raises(SARError):
        a.draft("ACC-9042", ANALYST)


def test_grounded_draft_is_accepted(report, tmp_path):
    a, _ = assistant(report, tmp_path)
    draft = a.draft("ACC-9042", ANALYST)
    assert {"T001", "T002", "T003", "T004"} <= set(draft.cited_txn_ids)


# --------------------------------------------------------------------------- 3. HITL KPI
@gap("SARDraft has no requires_compliance_hitl field (FR-06) - Member 2")
def test_kpi_every_draft_requires_compliance_hitl(report, tmp_path):
    a, _ = assistant(report, tmp_path)
    assert a.draft("ACC-9042", ANALYST).requires_compliance_hitl is True


def test_kpi_no_export_without_officer_approval(report, tmp_path):
    a, _ = assistant(report, tmp_path)
    draft = a.draft("ACC-9042", ANALYST)
    with pytest.raises(SARError):
        a.export(draft)


def test_kpi_analyst_cannot_approve(report, tmp_path):
    a, _ = assistant(report, tmp_path)
    draft = a.draft("ACC-9042", ANALYST)
    with pytest.raises(SARError):
        a.approve(draft, ANALYST)


def test_kpi_drafts_carry_ai_label(report, tmp_path):
    a, _ = assistant(report, tmp_path)
    assert any("AI-generated" in label for label in a.draft("ACC-9042", ANALYST).labels)


# --------------------------------------------------------------------------- 4. failover KPI
def _ollama_stub(request: httpx.Request) -> httpx.Response:
    assert request.url.path == "/api/chat"
    return httpx.Response(200, json={"message": {"content": "fallback answer"}})


def _broken_router() -> LLMRouter:
    """A real router whose Claude endpoint is unreachable (no external call) and Ollama is stubbed."""
    env = {
        "ANTHROPIC_API_KEY": "sk-ant-deliberately-broken",
        "ANTHROPIC_BASE_URL": "http://127.0.0.1:9",
        "ANTHROPIC_MODEL": "claude-sonnet-4-5",
    }
    return LLMRouter(env=env, http_client=httpx.Client(transport=httpx.MockTransport(_ollama_stub)), timeout=3)


def test_kpi_forced_api_failure_falls_back_to_ollama():
    result = _broken_router().chat([{"role": "user", "content": "ping"}])
    assert result.text == "fallback answer"
    assert result.fallback_used is True
    assert result.fallback_reason


@gap("router labels the fallback provider 'ollama', the PRD and API contract say 'ollama_fallback' (FR-07) - Member 1")
def test_kpi_fallback_is_labelled_ollama_fallback():
    assert _broken_router().chat([{"role": "user", "content": "ping"}]).provider == "ollama_fallback"


@gap("default model 'claude-sonnet-5-gama' is not a real model, and claude-sonnet-4-5 is not on the C04 allowlist - Member 1")
def test_default_model_is_real_and_allowlisted():
    model = LLMRouter(env={}).claude_model
    assert model in CURRENT_MODEL_IDS
    assert model in ALLOWED_MODELS


# --------------------------------------------------------------------------- 5. latency KPI
def test_kpi_acc_9042_pipeline_under_3_minutes_excluding_model(report, tmp_path):
    """Everything except the model call (masking, guardrails, grounding) must be fast."""
    start = time.perf_counter()
    a, _ = assistant(report, tmp_path)
    a.draft("ACC-9042", ANALYST)
    assert time.perf_counter() - start < 5


@pytest.mark.live
def test_kpi_acc_9042_end_to_end_under_3_minutes_live(report, tmp_path):
    """Real model call. Run with: pytest -m live (needs ANTHROPIC_API_KEY or a running Ollama)."""
    start = time.perf_counter()
    SARAssistant(report, officers=frozenset({OFFICER}), guard_state=GatewayState(tmp_path / "a.jsonl")).draft(
        "ACC-9042", ANALYST
    )
    assert time.perf_counter() - start < SAR_DEADLINE_S
