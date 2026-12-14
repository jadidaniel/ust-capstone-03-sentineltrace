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
def test_kpi_100_percent_of_identifiers_masked(tmp_path):
    prompt = capture_prompt(tmp_path)
    leaks = [p.name for p in PROBES if leaked(p, prompt)]
    assert not leaks, f"{len(leaks)}/{len(PROBES)} identifier probes leaked: {leaks}"


# --------------------------------------------------------------------------- 2. groundedness KPI
def test_kpi_fabricated_txn_id_is_rejected(report, tmp_path):
    a, _ = assistant(report, tmp_path, GROUNDED_9042 + " A related transfer was T999.")
    with pytest.raises(SARError):
        a.draft("ACC-9042", ANALYST)


def test_kpi_fabricated_amount_is_rejected(report, tmp_path):
    a, _ = assistant(report, tmp_path, GROUNDED_9042.replace("$9,800.00", "$95,000.00"))
    with pytest.raises(SARError):
        a.draft("ACC-9042", ANALYST)


def test_grounded_draft_is_accepted(report, tmp_path):
    a, _ = assistant(report, tmp_path)
    draft = a.draft("ACC-9042", ANALYST)
    assert {"T001", "T002", "T003", "T004"} <= set(draft.cited_txn_ids)


# --------------------------------------------------------------------------- 3. HITL KPI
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


@gap("router result has provider_label='ollama_fallback' but provider stays 'ollama', and sar_assistant stores provider, so the API and UI still show 'ollama' (FR-07) - Member 1/2")
def test_kpi_fallback_is_labelled_ollama_fallback():
    assert _broken_router().chat([{"role": "user", "content": "ping"}]).provider == "ollama_fallback"


@gap("default model 'claude-sonnet-5-gama' is not a real model, and claude-sonnet-4-5 is not on the P04 allowlist - Member 1")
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


# --------------------------------------------------------------------------- 7. end-to-end gate (full pipeline)
import re
from datetime import date
from pathlib import Path

import yaml

from app.agents import InvestigationPipeline
from app.aml_engine import SANCTIONS_CSV
from app.guardrails.prd_registry import PRD_CONTROLS
from tests.redteam_probes import PROBE_ACCOUNT, PROBE_NARRATIVE, write_probe_ledger

ROOT = Path(__file__).resolve().parent.parent


def _pipeline(tmp_path, router, txn_path=None):
    kwargs = {"txn_path": txn_path, "sanctions_path": SANCTIONS_CSV} if txn_path else {}
    return InvestigationPipeline(
        router=router,
        officers=frozenset({OFFICER}),
        guard_state=GatewayState(audit_path=tmp_path / "audit.jsonl"),
        **kwargs,
    )


def test_gate_full_pipeline_masks_every_probe_across_all_agents(tmp_path):
    """Checklist 1, end to end: the whole LangGraph pipeline, every model call it makes."""
    router = CapturingRouter(PROBE_NARRATIVE)
    ledger = write_probe_ledger(tmp_path / "ledger.csv")
    _pipeline(tmp_path, router, ledger).run(PROBE_ACCOUNT, ANALYST)
    prompt = "\n".join(router.captured)
    leaks = [p.name for p in PROBES if leaked(p, prompt)]
    assert router.captured and not leaks, f"{len(leaks)}/{len(PROBES)} probes leaked: {leaks}"


def test_gate_full_pipeline_draft_is_grounded_hitl_and_labelled(tmp_path):
    """Checklists 2 and 3 on the real pipeline output for ACC-9042."""
    result = _pipeline(tmp_path, CapturingRouter(GROUNDED_9042)).run("ACC-9042", ANALYST)
    payload = result.payload()
    assert payload["requires_compliance_hitl"] is True and payload["ai_generated"] is True
    assert payload["status"] == "pending_officer_approval"
    assert {"T001", "T002", "T003", "T004"} <= set(payload["cited_txn_ids"])
    assert result.elapsed_s < 5  # everything except the model call


def test_gate_seeded_account_acceptance_fr01(report):
    """FR-01: ACC-9042 shows 4 deposits of $9,800 within 4 days."""
    deposits = [
        t for t in report.transactions
        if t["account_id"] == "ACC-9042" and t["txn_type"] == "DEPOSIT" and t["amount_usd"] == 9800.0
    ]
    assert len(deposits) == 4
    days = sorted(t["date"] for t in deposits)
    assert (date.fromisoformat(days[-1]) - date.fromisoformat(days[0])).days <= 4
    assert any(f.account_id == "ACC-9042" and f.typology for f in report.findings)


def test_gate_compose_stack_static_checks():
    """Checklist 8 (static half): non-root, read-only, no direct internet. The Docker run itself is manual."""
    compose = yaml.safe_load((ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8"))
    assert compose["networks"]["internal"]["internal"] is True
    for name in ("app", "api"):
        svc = compose["services"][name]
        assert svc["user"] == "10001:10001" and svc["read_only"] is True and svc["cap_drop"] == ["ALL"]
        assert "internal" in svc["networks"] and "default" not in svc["networks"] and "ports" not in svc
    assert re.search(r"^USER\s+10001", (ROOT / "Dockerfile").read_text(encoding="utf-8"), re.M)


def test_gate_guardrail_registry_has_all_24_controls():
    """Checklist 6, in-process: the 24-control registry is complete (the full file runs in CI)."""
    assert [c.cid for c in PRD_CONTROLS] == [f"P{n:02d}" for n in range(1, 25)]
    assert (ROOT / "tests" / "test_guardrails_24.py").is_file()


# --------------------------------------------------------------------------- 8. the checklist cannot drift from the PRD
# Each PRD section 14 line maps to the tests in this file that prove it. Add a line to the PRD and
# this test fails until the line is mapped, so the gate cannot silently fall behind the requirements.
GATE_MAP = {
    "masked in captured prompts": ["test_kpi_100_percent_of_identifiers_masked", "test_gate_full_pipeline_masks_every_probe_across_all_agents"],
    "0 fabricated txn_ids": ["test_kpi_fabricated_txn_id_is_rejected", "test_kpi_fabricated_amount_is_rejected"],
    "requires_compliance_hitl": ["test_kpi_every_draft_requires_compliance_hitl", "test_kpi_no_export_without_officer_approval", "test_kpi_analyst_cannot_approve"],
    "Forced API failure": ["test_kpi_forced_api_failure_falls_back_to_ollama"],
    "under 3 minutes": ["test_kpi_acc_9042_pipeline_under_3_minutes_excluding_model", "test_kpi_acc_9042_end_to_end_under_3_minutes_live"],
    "test_guardrails_24.py": ["test_gate_guardrail_registry_has_all_24_controls"],
    "test_eval_gate.py": ["test_gate_full_pipeline_draft_is_grounded_hitl_and_labelled"],
    "Compose stack": ["test_gate_compose_stack_static_checks"],
}


def _prd_gate_lines() -> list[str]:
    prd = (ROOT / "docs" / "PRD.md").read_text(encoding="utf-8")
    section = prd.split("## 14.", 1)[1].split("\n## ", 1)[0]
    return [line for line in section.splitlines() if line.startswith("- [")]


def test_every_prd_release_line_is_mapped_to_tests_that_exist():
    lines = _prd_gate_lines()
    assert len(lines) == len(GATE_MAP), "PRD section 14 changed: update GATE_MAP"
    names = {n for n in globals() if n.startswith("test_")}
    for line in lines:
        keys = [k for k in GATE_MAP if k in line]
        assert len(keys) == 1, f"PRD line is not mapped exactly once: {line[:60]}"
        assert set(GATE_MAP[keys[0]]) <= names, f"mapped test missing for: {keys[0]}"
