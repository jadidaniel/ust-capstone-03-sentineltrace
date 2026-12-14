"""FR-08 review screen (Streamlit AppTest) driven through the real API. Offline: fake router, seeded ledger."""

from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from app.agents import InvestigationPipeline
from app.api import create_app
from app.guardrails.middleware import GatewayState
from ui.api_client import ApiClient

UI = Path(__file__).resolve().parent.parent / "ui" / "streamlit_app.py"
SECRET = "ui-test-secret-at-least-32-chars-long"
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


@pytest.fixture
def api(tmp_path):
    pipeline = InvestigationPipeline(
        router=FakeRouter(),
        officers=frozenset({OFFICER}),
        guard_state=GatewayState(audit_path=tmp_path / "audit.jsonl"),
    )
    return TestClient(
        create_app(secret=SECRET, officers=frozenset({OFFICER}), pipeline=pipeline, mock_issuer=True)
    )


@pytest.fixture
def app(api):
    at = AppTest.from_file(str(UI), default_timeout=60)
    at.session_state["api_client"] = ApiClient(http=api)
    at.run()
    return at


def draft_9042(at):
    at.selectbox[0].select("ACC-9042")
    at.run()
    click(at, "Investigate and draft SAR")


def click(at, label):
    next(b for b in at.button if b.label == label).click()
    at.run()


def text(at):
    return " ".join(e.value for e in at.text)


def test_review_screen_renders_tabs_from_api_data(app):
    assert not app.exception
    assert app.title[0].value == "AML/KYC Investigation Assistant"
    assert [t.label for t in app.tabs] == [
        "Findings", "Sanctions screening", "SAR drafts", "Customer onboarding (KYC)", "Guardrails",
    ]
    assert any(b.label == "Investigate and draft SAR" for b in app.button)
    assert "ACC-9042" in app.selectbox[0].options


def test_screen_reports_when_the_api_is_unreachable():
    def refuse(request):
        raise httpx.ConnectError("refused")

    at = AppTest.from_file(str(UI), default_timeout=60)
    at.session_state["api_client"] = ApiClient(
        http=httpx.Client(base_url="http://api.invalid", transport=httpx.MockTransport(refuse))
    )
    at.run()
    assert not at.exception
    assert any("API unavailable" in e.value for e in at.error)


def test_draft_shows_ai_label_hitl_flag_and_5ws_as_plain_text(app):
    draft_9042(app)
    assert not app.exception
    assert any("Awaiting officer" in m.value for m in app.markdown)
    shown = text(app)
    for label in ("Who:", "What:", "When:", "Where:", "Why:"):
        assert label in shown
    assert "T001" in " ".join(c.value for c in app.caption) and "AI-generated" in " ".join(
        c.value for c in app.caption
    )
    assert app.json[0].value.find('"requires_compliance_hitl": true') >= 0


def test_analyst_cannot_approve_from_the_ui(app):
    draft_9042(app)
    app.sidebar.text_input[1].set_value("intruder")
    app.run()
    click(app, "Approve")
    assert any("403" in e.value for e in app.error)
    assert not any(b.label == "Record as filed (internal)" for b in app.button)


def test_officer_edit_approve_file_flow(app, api):
    draft_9042(app)
    app.sidebar.text_input[1].set_value(OFFICER)
    app.run()

    next(t for t in app.toggle if t.label.startswith("Edit narrative")).set_value(True)
    app.run()
    area = app.text_area[0]
    area.set_value(area.value.replace("Why: the", "Why: reviewed by officer; the"))
    app.run()
    click(app, "Save edit")
    assert not app.error and "reviewed by officer" in text(app)

    next(t for t in app.toggle if t.label.startswith("Edit narrative")).set_value(True)
    app.run()
    app.text_area[0].set_value(app.text_area[0].value + " Also T999.")
    app.run()
    click(app, "Save edit")
    assert any("400" in e.value for e in app.error)  # ungrounded edit refused

    click(app, "Approve")
    assert any("Approved" in m.value for m in app.markdown)
    click(app, "Record as filed (internal)")
    assert any("Nothing was sent to a regulator" in i.value for i in app.info)
    assert any(d.label == "Export approved SAR" for d in app.get("download_button"))

    token = api.post("/auth/mock-token", json={"user_id": OFFICER, "role": "officer"}).json()["access_token"]
    case = api.get("/cases", headers={"Authorization": f"Bearer {token}"}).json()[0]
    assert case["filed"] is True and case["submitted_to_regulator"] is False


def test_findings_table_shows_timestamps(app):
    df = app.dataframe[0].value
    assert {"First seen", "Last seen"} <= set(df.columns) and df["First seen"].astype(bool).all()


def test_case_has_an_audit_trail_expander_with_readable_actions(app):
    draft_9042(app)
    assert not app.exception
    assert any(e.label == "Audit trail" for e in app.expander)
    trail = next(d.value for d in app.dataframe if "Action" in d.value.columns)
    assert list(trail.columns) == ["Time (UTC)", "Action", "Actor", "Status"]
    assert "SAR draft" in set(trail["Action"]) and "analyst-1" in set(trail["Actor"])
    assert not any("_" in a or "." in a for a in trail["Action"])


def test_ui_does_not_import_the_pipeline_or_a_model():
    source = UI.read_text(encoding="utf-8") + (UI.parent / "api_client.py").read_text(encoding="utf-8")
    for forbidden in ("app.agents", "app.llm_router", "import anthropic", "app.sar_assistant"):
        assert forbidden not in source


def test_kyc_tab_screens_an_alias_customer_and_shows_an_alert(app):
    tab_fields = {t.label: t for t in app.text_input}
    tab_fields["Full name"].set_value("Ilse M. Kantor")
    tab_fields["Mobile number (stored masked)"].set_value("+91 98765 43210")
    click(app, "Screen customer")
    assert not app.exception
    assert any(w.value.startswith("Alert:") for w in app.warning)
    shown = " ".join(c.value for c in app.caption) + " " + text(app)
    assert "Ilse Marrow Kantor" in shown
    assert "98765" not in shown  # the raw mobile number is never rendered


def test_kyc_tab_has_no_government_id_number_field(app):
    labels = " ".join(t.label.lower() for t in app.text_input)
    for forbidden in ("aadhaar", "pan", "passport number", "ssn", "licence number"):
        assert forbidden not in labels


def test_analyst_mode_hides_approve_and_reject_and_shows_the_pill(app):
    draft_9042(app)
    assert not app.exception
    labels = {b.label for b in app.button}
    assert "Approve" not in labels and "Reject" not in labels
    assert any("Analyst mode" in m.value for m in app.sidebar.markdown)
    assert any("Waiting for a Compliance Officer" in c.value for c in app.caption)


def test_case_stepper_marks_the_drafted_step_done_and_review_current(app):
    draft_9042(app)
    stepper = next(m.value for m in app.markdown if 'class="stepper"' in m.value)
    assert "\u2713 Drafted" in stepper and "step-current" in stepper


def test_erase_is_disabled_until_the_box_is_ticked(app):
    draft_9042(app)
    app.sidebar.text_input[1].set_value(OFFICER)
    app.run()
    erase = next(b for b in app.button if b.label == "Erase case data")
    assert erase.disabled
    next(c for c in app.checkbox if c.label == "I understand this cannot be undone").check()
    app.run()
    erase = next(b for b in app.button if b.label == "Erase case data")
    assert not erase.disabled
    erase.click()
    app.run()
    assert not app.exception
    assert any("No cases yet" in i.value for i in app.info)


@pytest.mark.xfail(strict=False, reason="needs workstream A")
def test_officer_edit_with_a_test_pan_is_refused_and_never_rendered(app):
    # TEMPORARY xfail: needs workstream A's review-text guard (P18). Remove the mark after the merge.
    draft_9042(app)
    app.sidebar.text_input[1].set_value(OFFICER)
    app.run()
    next(t for t in app.toggle if t.label.startswith("Edit narrative")).set_value(True)
    app.run()
    pan = " ".join(["4111"] + ["1111"] * 3)  # Luhn-valid test value, assembled at runtime
    app.text_area[0].set_value(app.text_area[0].value + f" Card {pan}.")
    app.run()
    click(app, "Save edit")
    assert any("400" in e.value and "P18" in e.value for e in app.error)
    everything = " ".join(
        [text(app)] + [m.value for m in app.markdown] + [c.value for c in app.caption] + [e.value for e in app.error]
    )
    assert "4111" not in everything


@pytest.mark.xfail(strict=False, reason="needs workstream B")
def test_guardrails_tab_lists_p01_to_p24_and_the_controls_metric(app):
    # TEMPORARY xfail: needs workstream B's GET /guardrails. Remove the mark after the merge.
    assert not app.exception
    metrics = {m.label: m.value for m in app.metric}
    assert metrics["Controls"] == "24"
    table = next(d.value for d in app.dataframe if "Also enforced by" in d.value.columns)
    assert list(table["ID"]) == [f"P{n:02d}" for n in range(1, 25)]


def test_guardrails_tab_shows_a_message_when_the_api_errors():
    def handler(request):
        if request.url.path == "/auth/mock-token":
            return httpx.Response(200, json={"access_token": "t", "expires_in": 600})
        if request.url.path == "/guardrails":
            return httpx.Response(500, json={"detail": "boom"})
        return httpx.Response(200, json=[])

    at = AppTest.from_file(str(UI), default_timeout=60)
    at.session_state["api_client"] = ApiClient(
        http=httpx.Client(base_url="http://api.invalid", transport=httpx.MockTransport(handler))
    )
    at.run()
    assert not at.exception
    assert any("Guardrail status unavailable" in w.value for w in at.warning)


def test_account_filter_narrows_the_findings_table(app):
    before = set(app.dataframe[0].value["Account"])
    assert len(before) > 1
    app.multiselect[0].select("ACC-9042")
    app.run()
    assert set(app.dataframe[0].value["Account"]) == {"ACC-9042"}
