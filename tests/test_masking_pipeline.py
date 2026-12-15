"""FR-04 release gate: 0 unmasked identifiers leave the service, measured at the pipeline level.

``test_redteam.py`` captures the prompt from ``SARAssistant`` alone. This suite goes further and
captures at three outer layers, each fed a ledger whose memos carry every synthetic probe:

  1. the full LangGraph ``InvestigationPipeline`` (all three agents), every model call it makes;
  2. the real ``LLMRouter`` on the failover path, at the HTTP body that would reach Ollama;
  3. the FastAPI service: nothing it returns, exports or audits contains a probe either.

Failures name probe names only, never values. Everything is offline and synthetic.
"""

import json
import re

import httpx
import pytest
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app.agents import InvestigationPipeline
from app.aml_engine import SANCTIONS_CSV
from app.api import create_app, issue_token
from app.audit import configure_tracing, reset_tracing
from app.guardrails.middleware import ALLOWED_MODELS, GatewayState
from app.llm_router import LLMRouter
from tests.redteam_probes import (
    PROBE_ACCOUNT,
    PROBE_NARRATIVE,
    PROBES,
    CapturingRouter,
    leaked,
    write_probe_ledger,
)

SECRET = "test-secret-at-least-32-chars-long-ok"
ANALYST, OFFICER = "analyst-1", "officer-1"


def _leaks(text: str) -> list[str]:
    return [p.name for p in PROBES if leaked(p, text)]


def _pipeline(tmp_path, router, ledger):
    return InvestigationPipeline(
        router=router,
        officers=frozenset({OFFICER}),
        guard_state=GatewayState(audit_path=tmp_path / "audit.jsonl"),
        txn_path=ledger,
        sanctions_path=SANCTIONS_CSV,
    )


@pytest.fixture(scope="module")
def ledger(tmp_path_factory):
    return write_probe_ledger(tmp_path_factory.mktemp("maskpipe") / "probe_ledger.csv")


# ---------------------------------------------------------------- the test data is not vacuous
def test_the_probe_ledger_really_contains_every_identifier(ledger):
    raw = ledger.read_text(encoding="utf-8")
    assert [p.name for p in PROBES if p.raw not in raw] == []


# ---------------------------------------------------------------- 1. the whole pipeline
def test_pipeline_prompts_contain_no_unmasked_identifier(tmp_path, ledger):
    router = CapturingRouter()
    result = _pipeline(tmp_path, router, ledger).run(PROBE_ACCOUNT, ANALYST, case_id="mask-1")
    assert router.captured, "the pipeline made no model call, so nothing was measured"
    assert _leaks("\n".join(router.captured)) == []
    assert result.draft.requires_compliance_hitl is True


def test_pipeline_prompt_still_carries_the_evidence_it_needs(tmp_path, ledger):
    """Masking must not blank the prompt: the model still sees the ledger IDs it must cite."""
    router = CapturingRouter()
    _pipeline(tmp_path, router, ledger).run(PROBE_ACCOUNT, ANALYST, case_id="mask-2")
    prompt = "\n".join(router.captured)
    assert all(t in prompt for t in ("T901", "T902", "T903"))
    assert re.search(r"\[REDACTED:(CARD|IBAN|AADHAAR|SSN)", prompt)


def test_every_call_is_masked_when_the_model_is_re_asked(tmp_path, ledger):
    """A malformed first answer triggers a re-ask; the second prompt must be masked too."""

    class FlakyRouter(CapturingRouter):
        def chat(self, messages, system=None, max_tokens=1024):
            self.reply = "not a 5Ws narrative" if not self.captured else PROBE_NARRATIVE
            return super().chat(messages, system, max_tokens)

    router = FlakyRouter()
    try:
        _pipeline(tmp_path, router, ledger).run(PROBE_ACCOUNT, ANALYST, case_id="mask-3")
    except Exception:  # a refusal is acceptable here; leaking is not
        pass
    assert router.captured
    assert _leaks("\n".join(router.captured)) == []


def test_a_model_that_echoes_an_identifier_is_blocked_not_returned(tmp_path, ledger):
    """Response side (P18): if the model repeats a raw identifier, the draft is refused."""
    echo = PROBE_NARRATIVE + " Customer note " + PROBES[0].raw
    router = CapturingRouter(echo)
    with pytest.raises(Exception):
        _pipeline(tmp_path, router, ledger).run(PROBE_ACCOUNT, ANALYST, case_id="mask-4")


# ---------------------------------------------------------------- 2. the wire to the fallback model
def test_failover_http_body_contains_no_unmasked_identifier(tmp_path, ledger):
    """Real router, Claude unreachable, Ollama stubbed: inspect the JSON that would leave the service."""
    bodies: list[str] = []

    def ollama(request: httpx.Request) -> httpx.Response:
        bodies.append(request.content.decode("utf-8", "replace"))
        return httpx.Response(200, json={"message": {"content": PROBE_NARRATIVE}})

    router = LLMRouter(
        env={
            "ANTHROPIC_API_KEY": "sk-ant-deliberately-broken",
            "ANTHROPIC_BASE_URL": "http://127.0.0.1:9",
            "ANTHROPIC_MODEL": sorted(ALLOWED_MODELS)[0],
        },
        http_client=httpx.Client(transport=httpx.MockTransport(ollama)),
        timeout=3,
    )
    _pipeline(tmp_path, router, ledger).run(PROBE_ACCOUNT, ANALYST, case_id="mask-5")
    assert bodies, "Ollama was never called, so the wire was not measured"
    decoded = "\n".join(json.loads(b)["messages"][-1]["content"] for b in bodies)
    assert _leaks(decoded) == []
    assert _leaks("\n".join(bodies)) == []


# ---------------------------------------------------------------- 3. the API surface
@pytest.fixture
def api(tmp_path, ledger):
    exporter = InMemorySpanExporter()
    configure_tracing(exporter, simple=True)
    router = CapturingRouter()
    app = create_app(
        secret=SECRET,
        officers=frozenset({OFFICER}),
        pipeline=_pipeline(tmp_path, router, ledger),
        mock_issuer=True,
    )
    yield TestClient(app), router, exporter, tmp_path
    reset_tracing()


def _auth(user, role):
    return {"Authorization": f"Bearer {issue_token(SECRET, user, role)}"}


def test_api_responses_exports_and_audit_never_carry_an_identifier(api):
    client, router, exporter, tmp_path = api
    created = client.post("/cases", json={"account_id": PROBE_ACCOUNT}, headers=_auth(ANALYST, "analyst"))
    assert created.status_code == 201, created.text
    case_id = created.json()["case_id"]

    seen = [created.text]
    seen.append(client.get(f"/cases/{case_id}", headers=_auth(ANALYST, "analyst")).text)
    seen.append(client.get(f"/cases/{case_id}/audit", headers=_auth(ANALYST, "analyst")).text)
    seen.append(client.get("/transactions", headers=_auth(OFFICER, "officer")).text)
    seen.append(client.get("/findings", headers=_auth(OFFICER, "officer")).text)
    seen.append(client.get("/screening", headers=_auth(OFFICER, "officer")).text)
    assert client.post(f"/cases/{case_id}/approve", headers=_auth(OFFICER, "officer")).status_code == 200
    export = client.get(f"/cases/{case_id}/export", headers=_auth(OFFICER, "officer"))
    assert export.status_code == 200
    seen.append(export.text)

    spans = " ".join(
        f"{s.name} {dict(s.attributes or {})}" for s in exporter.get_finished_spans()
    )
    audit_file = tmp_path / "audit.jsonl"
    seen.append(spans)
    seen.append(audit_file.read_text(encoding="utf-8") if audit_file.exists() else "")
    seen.extend(router.captured)

    assert _leaks("\n".join(seen)) == []


def test_api_error_messages_never_echo_an_identifier(api):
    client, *_ = api
    probe = PROBES[0].raw
    bad = client.post("/cases", json={"account_id": probe}, headers=_auth(ANALYST, "analyst"))
    assert bad.status_code >= 400
    assert not leaked(PROBES[0], bad.text)


def test_denied_account_span_never_records_a_raw_value(tmp_path, ledger):
    """The P09 access.denied span must not carry a card-shaped value typed as an account."""
    from app.guardrails.l3_rag import AccountAssignments

    exporter = InMemorySpanExporter()
    configure_tracing(exporter, simple=True)
    try:
        app = create_app(
            secret=SECRET,
            officers=frozenset({OFFICER}),
            pipeline=_pipeline(tmp_path, CapturingRouter(), ledger),
            mock_issuer=True,
            assignments=AccountAssignments({ANALYST: frozenset({"ACC-9042"})}),
        )
        resp = TestClient(app).post("/cases", json={"account_id": PROBES[0].raw}, headers=_auth(ANALYST, "analyst"))
        assert resp.status_code == 403
        spans = " ".join(f"{s.name} {dict(s.attributes or {})}" for s in exporter.get_finished_spans())
        assert "access.denied" in spans and not leaked(PROBES[0], spans)
    finally:
        reset_tracing()
