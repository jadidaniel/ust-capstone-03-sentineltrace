"""FR-03, FR-05, FR-06, FR-09, FR-10: agents, SAR schema, groundedness and audit spans."""

import copy
from types import SimpleNamespace

import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app.agents import (
    InvestigationPipeline,
    SanctionsScreenAgent,
    SARDrafterAgent,
    ToolScopeError,
    TxnAnalyzerAgent,
)
from app.aml_engine import analyze, screen_counterparties
from app.audit import configure_tracing, reset_tracing
from app.guardrails.groundedness import amounts_in, ungrounded_amounts
from app.guardrails.middleware import GatewayState
from app.sar_assistant import SARError
from app.sar_schema import SECTIONS, missing_sections, parse_5ws, schema_errors, validate_sar

ANALYST, OFFICER = "analyst-1", "officer-1"
NARRATIVE = (
    "Who: account ACC-9042 held by the customer. "
    "What: four cash deposits of $9,800.00 (T001, T002, T003, T004) totalling $39,200.00, "
    "consistent with structuring. When: 2026-11-02 to 2026-11-05. Where: branch and ATM. "
    "Why: the repeated deposits sit just under the reporting threshold."
)


class FakeRouter:
    claude_model = "claude-sonnet-5-gama"

    def __init__(self, text=NARRATIVE, provider="claude", fallback_reason=None):
        self.text, self.provider, self.fallback_reason = text, provider, fallback_reason
        self.sent: list[str] = []

    def chat(self, messages, system=None, max_tokens=1024):
        self.sent.append(messages[0]["content"])
        return SimpleNamespace(
            text=self.text,
            provider=self.provider,
            fallback_used=self.provider != "claude",
            fallback_reason=self.fallback_reason,
        )


@pytest.fixture
def spans():
    exporter = InMemorySpanExporter()
    configure_tracing(exporter, simple=True)
    yield exporter
    reset_tracing()


def make_pipeline(tmp_path, router=None, **kw):
    return InvestigationPipeline(
        router=router or FakeRouter(),
        officers=frozenset({OFFICER}),
        guard_state=GatewayState(audit_path=tmp_path / "audit.jsonl"),
        **kw,
    )


def write_csv(path, header, rows):
    path.write_text("\n".join([header, *rows]) + "\n", encoding="utf-8")
    return path


# ------------------------------------------------------------------ pipeline (FR-10)
def test_pipeline_runs_three_agents_and_returns_valid_sar(tmp_path):
    result = make_pipeline(tmp_path).run("ACC-9042", ANALYST, case_id="case-1")
    assert result.case_id == "case-1" and result.account_id == "ACC-9042"
    assert list(result.step_seconds) == ["TxnAnalyzerAgent", "SanctionsScreenAgent", "SARDrafterAgent"]
    assert result.elapsed_s < 180  # PRD: under 3 minutes (live latency is in the live test)
    payload = result.payload()
    assert payload["requires_compliance_hitl"] is True and payload["ai_generated"] is True
    assert payload["status"] == "pending_officer_approval"
    assert payload["cited_txn_ids"] == ["T001", "T002", "T003", "T004"]
    assert set(payload["narrative"]) == set(SECTIONS)
    assert [f["typology"] for f in payload["findings"]] == ["structuring"]


def test_pipeline_payload_tracks_officer_approval(tmp_path):
    result = make_pipeline(tmp_path).run("ACC-9042", ANALYST)
    result.assistant.approve(result.draft, OFFICER)
    payload = result.payload()
    assert payload["status"] == "approved" and payload["approved_by"] == OFFICER
    assert payload["requires_compliance_hitl"] is True


def test_pipeline_account_without_findings_is_refused(tmp_path):
    with pytest.raises(SARError, match="no findings"):
        make_pipeline(tmp_path).run("ACC-8821", ANALYST)


def test_pipeline_rejects_hallucinated_txn_id(tmp_path):
    pipeline = make_pipeline(tmp_path, router=FakeRouter(NARRATIVE + " Also T999."))
    with pytest.raises(SARError, match="not in the findings"):
        pipeline.run("ACC-9042", ANALYST)


def test_drafter_only_sees_the_accounts_own_transactions(tmp_path):
    router = FakeRouter()
    make_pipeline(tmp_path, router=router).run("ACC-9042", ANALYST)
    sent = " ".join(router.sent)
    assert "T001" in sent and "ACC-1177" not in sent


def test_fallback_provider_is_reported_in_draft_and_span(tmp_path, spans):
    router = FakeRouter(provider="ollama", fallback_reason="TimeoutError")
    result = make_pipeline(tmp_path, router=router).run("ACC-9042", ANALYST)
    assert result.payload()["provider"] == "ollama"
    llm = next(s for s in spans.get_finished_spans() if s.name == "llm.chat")
    assert llm.attributes["llm.provider"] == "ollama"
    assert llm.attributes["llm.fallback_used"] is True
    assert llm.attributes["llm.fallback_reason"] == "TimeoutError"


# ------------------------------------------------------------------ tool scope
def test_agent_cannot_use_a_tool_outside_its_scope(spans):
    with pytest.raises(ToolScopeError):
        with TxnAnalyzerAgent().use_tool("draft_sar", case_id="c", actor="a"):
            pass
    assert [s.name for s in spans.get_finished_spans()] == ["tool.denied"]


def test_tool_scopes_are_disjoint():
    scopes = [a.tools for a in (TxnAnalyzerAgent, SanctionsScreenAgent, SARDrafterAgent)]
    assert not (scopes[0] & scopes[1] or scopes[0] & scopes[2] or scopes[1] & scopes[2])


# ------------------------------------------------------------------ audit spans (FR-09)
def test_every_step_emits_a_span_with_case_and_actor(tmp_path, spans):
    make_pipeline(tmp_path).run("ACC-9042", ANALYST, case_id="case-77")
    finished = spans.get_finished_spans()
    names = {s.name for s in finished}
    assert {
        "pipeline.investigate", "tool.analyze_ledger", "tool.screen_sanctions",
        "tool.draft_sar", "sar.draft", "llm.chat",
    } <= names
    for s in finished:
        assert s.attributes["case.id"] == "case-77" and s.attributes["actor.id"] == ANALYST


def test_spans_never_carry_narrative_or_identifiers(tmp_path, spans):
    make_pipeline(tmp_path).run("ACC-9042", ANALYST)
    blob = " ".join(str(v) for s in spans.get_finished_spans() for v in s.attributes.values())
    assert "held by the customer" not in blob and "9,800" not in blob
    assert "4111" not in blob


def test_failed_step_records_only_the_exception_class(tmp_path, spans):
    with pytest.raises(SARError):
        make_pipeline(tmp_path, router=FakeRouter(NARRATIVE + " T999")).run("ACC-9042", ANALYST)
    failed = next(s for s in spans.get_finished_spans() if s.name == "sar.draft")
    assert failed.attributes["error.type"] == "SARError"
    assert "T999" not in str(failed.status.description)


# ------------------------------------------------------------------ sanctions screening (FR-03)
SAN_HEADER = "entity_name,entity_type,list_source,program,country,status"
TXN_HEADER = "txn_id,date,account_id,counterparty,txn_type,amount_usd,channel,memo"


@pytest.fixture
def screening_files(tmp_path):
    txns = write_csv(
        tmp_path / "t.csv",
        TXN_HEADER,
        [
            "T100,2026-11-02,ACC-A,Volkov Meridian Holdings,WIRE_OUT,500.00,WIRE,pay",
            "T101,2026-11-03,ACC-A,Volkov Meridian Holding,WIRE_OUT,500.00,WIRE,pay",
            "T102,2026-11-04,ACC-A,Acme Plumbing Ltd,WIRE_OUT,500.00,WIRE,pay",
        ],
    )
    san = write_csv(
        tmp_path / "s.csv", SAN_HEADER, ["Volkov Meridian Holdings,ENTITY,SYNTHETIC-TEST,SYN-PROG-A,XX,SANCTIONED"]
    )
    return txns, san


def test_every_hit_has_a_score_and_match_type(screening_files):
    hits = screen_counterparties(*screening_files)
    by_id = {h.txn_id: h for h in hits}
    assert by_id["T100"].score == 1.0 and by_id["T100"].match_type == "exact"
    assert 0.9 <= by_id["T101"].score < 1.0 and by_id["T101"].match_type == "near"
    assert "T102" not in by_id


def test_threshold_is_configurable(screening_files):
    assert {h.txn_id for h in screen_counterparties(*screening_files, threshold=0.999)} == {"T100"}
    assert {h.txn_id for h in screen_counterparties(*screening_files, threshold=0.5)} >= {"T100", "T101"}


def test_threshold_env_var_and_validation(screening_files, monkeypatch):
    monkeypatch.setenv("SANCTIONS_MATCH_THRESHOLD", "0.999")
    assert {h.txn_id for h in screen_counterparties(*screening_files)} == {"T100"}
    for bad in (0, 1.5, -0.2):
        with pytest.raises(ValueError):
            SanctionsScreenAgent(threshold=bad)


def test_screening_agent_filters_to_the_requested_account(screening_files):
    txns, san = screening_files
    screening = SanctionsScreenAgent(txns, san, threshold=0.9).run("ACC-A", case_id="c", actor="a")
    assert {h.txn_id for h in screening.hits} == {"T100", "T101"}
    assert {f.typology for f in screening.findings} == {"sanctions_match", "sanctions_near_match"}
    assert not SanctionsScreenAgent(txns, san).run("ACC-ZZZ", case_id="c", actor="a").hits


def test_shipped_data_has_screening_hits_for_the_review_screen():
    hits = analyze().screening_hits
    assert len(hits) == 8
    assert {h.match_type for h in hits} == {"exact", "near"}


# ------------------------------------------------------------------ schema (FR-06, #22, #23)
@pytest.fixture
def payload(tmp_path):
    return make_pipeline(tmp_path).run("ACC-9042", ANALYST).payload()


def test_schema_accepts_pipeline_payload(payload):
    validate_sar(payload)


@pytest.mark.parametrize("field,value", [("requires_compliance_hitl", False), ("ai_generated", False)])
def test_schema_pins_hitl_and_ai_label(payload, field, value):
    payload[field] = value
    assert schema_errors(payload) == [f"{field}: const"]


def test_schema_rejects_missing_section_bad_id_and_extra_field(payload):
    broken = copy.deepcopy(payload)
    del broken["narrative"]["why"]
    broken["cited_txn_ids"] = ["T001", "TXN-1"]
    broken["unexpected"] = "x"
    errors = schema_errors(broken)
    assert any(e.startswith("narrative") for e in errors)
    assert any(e.startswith("cited_txn_ids/1") for e in errors)
    assert any("additionalProperties" in e for e in errors)
    with pytest.raises(ValueError, match="schema validation"):
        validate_sar(broken)


def test_schema_errors_do_not_echo_values(payload):
    payload["narrative"]["who"] = ""
    assert all("held by" not in e for e in schema_errors(payload))


# ------------------------------------------------------------------ 5Ws parser
def test_parse_inline_labels_keeps_trailing_period_after_a_date():
    sections = parse_5ws(NARRATIVE)
    assert sections["when"] == "2026-11-02 to 2026-11-05."
    assert not missing_sections(sections)


def test_parse_markdown_bold_labels():
    text = "**Who:** account ACC-1\n**What:** deposits T001\n**When:** Nov\n**Where:** ATM\n**Why:** structuring"
    assert parse_5ws(text) == {
        "who": "account ACC-1", "what": "deposits T001", "when": "Nov", "where": "ATM", "why": "structuring",
    }


def test_parse_heading_lines_and_numbered_lists():
    text = "## Who\nacct ACC-1\n\n## What\ndeposits T001\n\n1. When: Nov\n2. Where: ATM\n3. Why: structuring"
    sections = parse_5ws(text)
    assert not missing_sections(sections)
    assert sections["where"] == "ATM" and sections["when"] == "Nov"


def test_parse_reports_missing_sections():
    assert missing_sections(parse_5ws("Who: a. What: b. Why: c.")) == ["when", "where"]
    assert missing_sections(parse_5ws("no labels here")) == list(SECTIONS)


def test_prose_words_without_a_colon_are_not_labels():
    text = "Who: a customer. What: deposits show when and where cash moved. When: Nov. Where: ATM. Why: pattern."
    sections = parse_5ws(text)
    assert sections["what"] == "deposits show when and where cash moved."
    assert sections["when"] == "Nov." and sections["where"] == "ATM."


# ------------------------------------------------------------------ groundedness (#20)
SOURCES = ["T001 | 2026-11-02 | DEPOSIT | 9800.0 | BRANCH", "structuring totalling $39,200.00"]


def test_amount_extraction_formats():
    assert amounts_in("$9,800.00 and 9800.00 and 12,500 USD and $500") == {980000, 1250000, 50000}
    assert amounts_in("on 2026-11-02, 4 deposits, ticket 20261110, version 3.2.1") == set()


def test_grounded_amounts_pass_and_fabricated_fail():
    assert ungrounded_amounts("deposits of $9,800 totalling 39,200.00", SOURCES) == []
    assert ungrounded_amounts("total of $41,500.00", SOURCES) == ["41,500.00"]


def test_date_digits_cannot_excuse_a_made_up_amount():
    assert ungrounded_amounts("paid $11.00", SOURCES) == ["11.00"]
    assert ungrounded_amounts("paid $2,026.00", SOURCES) == ["2,026.00"]


# ------------------------------------------------------------------ LangGraph orchestration
def test_graph_has_the_three_agent_nodes_in_order(tmp_path):
    graph = make_pipeline(tmp_path).graph.get_graph()
    assert {"analyze", "screen", "draft"} <= set(graph.nodes)
    edges = {(e.source, e.target) for e in graph.edges}
    assert {("__start__", "analyze"), ("analyze", "screen"), ("screen", "draft"), ("draft", "__end__")} <= edges
    assert ("screen", "__end__") in edges  # conditional early exit


def test_mermaid_diagram_names_all_nodes(tmp_path):
    diagram = make_pipeline(tmp_path).mermaid()
    assert all(node in diagram for node in ("analyze", "screen", "draft"))


def test_clean_account_exits_early_without_a_model_call_or_draft_span(tmp_path, spans):
    router = FakeRouter()
    with pytest.raises(SARError, match="no findings"):
        make_pipeline(tmp_path, router=router).run("ACC-8821", ANALYST)
    names = {s.name for s in spans.get_finished_spans()}
    assert router.sent == []
    assert {"tool.analyze_ledger", "tool.screen_sanctions"} <= names
    assert not names & {"tool.draft_sar", "sar.draft", "llm.chat"}


def test_all_spans_share_one_trace_under_the_pipeline_root(tmp_path, spans):
    make_pipeline(tmp_path).run("ACC-9042", ANALYST)
    finished = spans.get_finished_spans()
    roots = [s for s in finished if s.parent is None]
    assert [s.name for s in roots] == ["pipeline.investigate"]
    assert len({s.context.trace_id for s in finished}) == 1
    by_id = {s.context.span_id: s for s in finished}
    llm = next(s for s in finished if s.name == "llm.chat")
    chain = []
    node = llm
    while node.parent is not None:
        node = by_id[node.parent.span_id]
        chain.append(node.name)
    assert chain == ["sar.draft", "tool.draft_sar", "pipeline.investigate"]


def test_graph_state_carries_step_timings_for_all_three_agents(tmp_path):
    result = make_pipeline(tmp_path).run("ACC-9042", ANALYST)
    assert all(seconds >= 0 for seconds in result.step_seconds.values())
    assert sum(result.step_seconds.values()) <= result.elapsed_s
