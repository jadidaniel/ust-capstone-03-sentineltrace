"""Live end-to-end check on the seeded account. Opt-in: ``pytest -m live``.

Runs the real three-agent pipeline against Claude through the proxy and checks the PRD
targets: SAR draft for ACC-9042 in under 3 minutes, schema-valid, HITL-flagged, grounded.
"""

import os

import pytest
from dotenv import load_dotenv

from app.agents import InvestigationPipeline
from app.guardrails.middleware import GatewayState

load_dotenv()

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(not os.getenv("ANTHROPIC_API_KEY"), reason="ANTHROPIC_API_KEY not set"),
]


def test_live_pipeline_drafts_acc_9042_within_three_minutes(tmp_path):
    pipeline = InvestigationPipeline(
        officers=frozenset({"officer-1"}),
        guard_state=GatewayState(audit_path=tmp_path / "audit.jsonl"),
    )
    result = pipeline.run("ACC-9042", "analyst-1")

    payload = result.payload()  # schema-valid, requires_compliance_hitl pinned True
    assert result.elapsed_s < 180
    assert payload["provider"] == "claude"
    assert payload["requires_compliance_hitl"] is True
    assert payload["status"] == "pending_officer_approval"
    assert {"T001", "T002", "T003", "T004"} <= set(payload["cited_txn_ids"])


def _ollama_model_available() -> bool:
    import httpx

    model = os.getenv("OLLAMA_MODEL", "llama3.1:8b")
    base = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
    try:
        tags = httpx.get(f"{base}/api/tags", timeout=3).json().get("models", [])
    except Exception:
        return False
    return any(m.get("name") == model for m in tags)


@pytest.mark.skipif(not _ollama_model_available(), reason="Ollama model not available locally")
def test_live_forced_claude_failure_still_drafts_via_ollama_within_three_minutes(tmp_path):
    from app.llm_router import LLMRouter

    # No API key in this env, so Claude is unavailable and the router must fall back.
    router = LLMRouter(
        env={
            "OLLAMA_BASE_URL": os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"),
            "OLLAMA_MODEL": os.getenv("OLLAMA_MODEL", "llama3.1:8b"),
        }
    )
    pipeline = InvestigationPipeline(
        router=router,
        officers=frozenset({"officer-1"}),
        guard_state=GatewayState(audit_path=tmp_path / "audit.jsonl"),
    )
    result = pipeline.run("ACC-9042", "analyst-1")

    payload = result.payload()
    assert payload["provider"] == "ollama"
    assert payload["requires_compliance_hitl"] is True
    assert result.elapsed_s < 180
