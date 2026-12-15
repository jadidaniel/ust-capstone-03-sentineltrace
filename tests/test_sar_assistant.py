from types import SimpleNamespace

import pytest

from app.aml_engine import analyze
from app.guardrails.middleware import GatewayState
from app.sar_assistant import SARAssistant, SARError

OFFICER = "officer-1"
ANALYST = "analyst-1"

NARRATIVE_9042 = (
    "Who: account ACC-9042 held by the customer. "
    "What: four cash deposits of 9800.00 (T001, T002, T003, T004) totalling 39200.00, "
    "consistent with structuring. "
    "When: 2026-11-02 to 2026-11-05. "
    "Where: branch and ATM. "
    "Why: the repeated deposits sit just under the reporting threshold."
)


class FakeRouter:
    claude_model = "claude-sonnet-5-gama"

    def __init__(self, text):
        self.text = text
        self.sent: list[str] = []

    def chat(self, messages, system=None, max_tokens=1024):
        self.sent.append(messages[0]["content"])
        return SimpleNamespace(text=self.text, provider="claude")


@pytest.fixture(scope="module")
def report():
    return analyze()


def make_assistant(report, tmp_path, text=NARRATIVE_9042):
    router = FakeRouter(text)
    assistant = SARAssistant(
        report,
        officers=frozenset({OFFICER}),
        router=router,
        guard_state=GatewayState(audit_path=tmp_path / "audit.jsonl"),
    )
    return assistant, router


def test_draft_cites_only_real_txn_ids(report, tmp_path):
    assistant, _ = make_assistant(report, tmp_path)
    draft = assistant.draft("ACC-9042", ANALYST)
    assert draft.cited_txn_ids == ["T001", "T002", "T003", "T004"]
    assert draft.status == "pending_officer_approval"
    assert any("AI-generated" in label for label in draft.labels)


def test_hallucinated_txn_id_is_rejected(report, tmp_path):
    assistant, _ = make_assistant(report, tmp_path, text=NARRATIVE_9042 + " See also T999.")
    with pytest.raises(SARError, match="not in the findings"):
        assistant.draft("ACC-9042", ANALYST)


def test_narrative_without_citations_is_rejected(report, tmp_path):
    assistant, _ = make_assistant(report, tmp_path, text="Deposits were made in cash over several days.")
    with pytest.raises(SARError, match="no transaction IDs"):
        assistant.draft("ACC-9042", ANALYST)


def test_card_numbers_never_reach_the_llm(report, tmp_path):
    narrative = (
        "Who: account ACC-1177. What: card data in memos of T011 and T013. "
        "When: on the dates of T011 and T013. Where: free-text memo fields. Why: data handling issue."
    )
    assistant, router = make_assistant(report, tmp_path, text=narrative)
    assistant.draft("ACC-1177", ANALYST)
    sent = " ".join(router.sent)
    assert "4111 1111 1111 1111" not in sent
    assert "5555 5555 5555 4444" not in sent
    assert "[REDACTED:CARD]" in sent


def test_unflagged_account_cannot_be_drafted(report, tmp_path):
    assistant, _ = make_assistant(report, tmp_path)
    with pytest.raises(SARError, match="no findings"):
        assistant.draft("ACC-8821", ANALYST)


def test_export_blocked_until_officer_approves(report, tmp_path):
    assistant, _ = make_assistant(report, tmp_path)
    draft = assistant.draft("ACC-9042", ANALYST)
    with pytest.raises(SARError, match="requires Compliance Officer approval"):
        assistant.export(draft)


def test_drafting_analyst_cannot_approve_own_sar(report, tmp_path):
    assistant = SARAssistant(
        report,
        officers=frozenset({ANALYST}),
        router=FakeRouter(NARRATIVE_9042),
        guard_state=GatewayState(audit_path=tmp_path / "audit.jsonl"),
    )
    draft = assistant.draft("ACC-9042", ANALYST)
    with pytest.raises(SARError, match="cannot approve their own"):
        assistant.approve(draft, ANALYST)


def test_unlisted_user_cannot_approve(report, tmp_path):
    assistant, _ = make_assistant(report, tmp_path)
    draft = assistant.draft("ACC-9042", ANALYST)
    with pytest.raises(SARError, match="listed Compliance Officer"):
        assistant.approve(draft, "random-user")


def test_officer_approval_enables_export(report, tmp_path):
    assistant, _ = make_assistant(report, tmp_path)
    draft = assistant.draft("ACC-9042", ANALYST)
    assistant.approve(draft, OFFICER)
    assert draft.status == "approved" and draft.approved_by == OFFICER
    exported = assistant.export(draft)
    assert "Approved by: officer-1" in exported and "T001" in exported


def test_rejected_draft_cannot_be_exported(report, tmp_path):
    assistant, _ = make_assistant(report, tmp_path)
    draft = assistant.draft("ACC-9042", ANALYST)
    assistant.approve(draft, OFFICER, decision=False)
    assert draft.status == "rejected"
    with pytest.raises(SARError):
        assistant.export(draft)


def test_fabricated_amount_is_rejected(report, tmp_path):
    assistant, _ = make_assistant(report, tmp_path, text=NARRATIVE_9042.replace("39200.00", "$41,500.00"))
    with pytest.raises(SARError, match="amount"):
        assistant.draft("ACC-9042", ANALYST)


def test_grounded_amounts_with_dollar_formatting_pass(report, tmp_path):
    text = NARRATIVE_9042.replace("9800.00", "$9,800.00").replace("39200.00", "$39,200.00")
    assistant, _ = make_assistant(report, tmp_path, text=text)
    assert assistant.draft("ACC-9042", ANALYST).status == "pending_officer_approval"


def test_narrative_missing_a_w_section_is_rejected(report, tmp_path):
    text = NARRATIVE_9042.replace("Where: branch and ATM. ", "")
    assistant, _ = make_assistant(report, tmp_path, text=text)
    with pytest.raises(SARError, match="missing 5W section.*where"):
        assistant.draft("ACC-9042", ANALYST)


def test_draft_carries_sections_case_id_and_hitl_flag(report, tmp_path):
    assistant, _ = make_assistant(report, tmp_path)
    draft = assistant.draft("ACC-9042", ANALYST, case_id="case-42")
    assert draft.case_id == "case-42"
    assert set(draft.sections) == {"who", "what", "when", "where", "why"}
    assert draft.sections["when"] == "2026-11-02 to 2026-11-05."
    assert draft.requires_compliance_hitl is True


def test_reporting_threshold_may_be_quoted_but_other_figures_may_not(report, tmp_path):
    quoted = NARRATIVE_9042.replace("Why: the", "Why: just under the $10,000 reporting threshold; the")
    assistant, _ = make_assistant(report, tmp_path, text=quoted)
    assert assistant.draft("ACC-9042", ANALYST).status == "pending_officer_approval"
    other = NARRATIVE_9042.replace("Why: the", "Why: just under the $12,000 threshold; the")
    assistant, _ = make_assistant(report, tmp_path, text=other)
    with pytest.raises(SARError, match="amount"):
        assistant.draft("ACC-9042", ANALYST)


# ------------------------------------------------------------------ officer edit (FR-08)
def test_officer_edit_is_regrounded_and_keeps_draft_pending(report, tmp_path):
    assistant, _ = make_assistant(report, tmp_path)
    draft = assistant.draft("ACC-9042", ANALYST, case_id="case-9")
    edited = NARRATIVE_9042.replace("Why: the repeated", "Why: the repeated, reviewed by officer")
    assistant.edit(draft, OFFICER, edited)
    assert draft.narrative == edited
    assert draft.status == "pending_officer_approval"
    assert draft.edited_by == OFFICER and draft.requires_compliance_hitl is True
    assert "Edited by: officer-1" not in assistant.draft("ACC-9042", ANALYST).narrative  # fresh draft untouched


def test_officer_edit_cannot_add_unknown_txn_or_amount(report, tmp_path):
    assistant, _ = make_assistant(report, tmp_path)
    draft = assistant.draft("ACC-9042", ANALYST)
    original = draft.narrative
    with pytest.raises(SARError, match="not in the findings"):
        assistant.edit(draft, OFFICER, NARRATIVE_9042 + " Also T999.")
    with pytest.raises(SARError, match="amount"):
        assistant.edit(draft, OFFICER, NARRATIVE_9042.replace("39200.00", "$41,500.00"))
    assert draft.narrative == original and draft.edited_by is None


def test_edit_requires_listed_officer_who_is_not_the_drafter(report, tmp_path):
    assistant, _ = make_assistant(report, tmp_path)
    draft = assistant.draft("ACC-9042", ANALYST)
    with pytest.raises(SARError, match="listed Compliance Officer"):
        assistant.edit(draft, "random-user", NARRATIVE_9042)
    assistant.officers = frozenset({ANALYST, OFFICER})
    with pytest.raises(SARError, match="cannot approve their own"):
        assistant.edit(draft, ANALYST, NARRATIVE_9042)


def test_edit_not_allowed_after_decision(report, tmp_path):
    assistant, _ = make_assistant(report, tmp_path)
    draft = assistant.draft("ACC-9042", ANALYST)
    assistant.approve(draft, OFFICER)
    with pytest.raises(SARError, match="already approved"):
        assistant.edit(draft, OFFICER, NARRATIVE_9042)


def test_export_names_the_editing_officer(report, tmp_path):
    assistant, _ = make_assistant(report, tmp_path)
    draft = assistant.draft("ACC-9042", ANALYST)
    assistant.edit(draft, OFFICER, NARRATIVE_9042)
    assistant.approve(draft, OFFICER)
    exported = assistant.export(draft)
    assert "Edited by: officer-1" in exported and "Approved by: officer-1" in exported


# ------------------------------------------------------------------ review audit spans (FR-08, #24)
@pytest.fixture
def review_spans():
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    from app.audit import configure_tracing, reset_tracing

    exporter = InMemorySpanExporter()
    configure_tracing(exporter, simple=True)
    yield exporter
    reset_tracing()


@pytest.mark.parametrize("action", ["approve", "reject", "edit"])
def test_each_officer_action_is_audited_with_case_and_actor(report, tmp_path, review_spans, action):
    assistant, _ = make_assistant(report, tmp_path)
    draft = assistant.draft("ACC-9042", ANALYST, case_id="case-audit")
    review_spans.clear()
    if action == "edit":
        assistant.edit(draft, OFFICER, NARRATIVE_9042)
    else:
        assistant.approve(draft, OFFICER, decision=action == "approve")
    span = next(s for s in review_spans.get_finished_spans() if s.name == "sar.review")
    assert span.attributes["action"] == action
    assert span.attributes["case.id"] == "case-audit" and span.attributes["actor.id"] == OFFICER
    assert "held by the customer" not in " ".join(str(v) for v in span.attributes.values())


def test_refused_review_is_audited_with_error_class_only(report, tmp_path, review_spans):
    assistant, _ = make_assistant(report, tmp_path)
    draft = assistant.draft("ACC-9042", ANALYST)
    review_spans.clear()
    with pytest.raises(SARError):
        assistant.approve(draft, "random-user")
    span = next(s for s in review_spans.get_finished_spans() if s.name == "sar.review")
    assert span.attributes["error.type"] == "SARPermissionError"


def test_prompt_names_all_five_parts_and_the_token_cap_leaves_room_for_them():
    from app.sar_assistant import NARRATIVE_MAX_TOKENS, PROMPT_TEMPLATE

    for label in ("Who:", "What:", "When:", "Where:", "Why:"):
        assert label in PROMPT_TEMPLATE
    assert NARRATIVE_MAX_TOKENS >= 1500  # 900 truncated verbose models before When/Where/Why
