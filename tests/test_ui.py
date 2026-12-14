"""FR-08 review screen (Streamlit AppTest) driven through the real API and the sign-in page.

Offline: fake router, seeded ledger, a throwaway SQLite user database."""

from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from app.agents import InvestigationPipeline
from app.api import create_app
from app.demo_users import DemoUsers
from app.guardrails.middleware import GatewayState
from ui.api_client import ApiClient

UI = Path(__file__).resolve().parent.parent / "ui" / "streamlit_app.py"
SECRET = "ui-test-secret-at-least-32-chars-long"
OFFICER = "officer-1"
PASSWORD = "Test-Only-Pass-1"  # synthetic test credential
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
    users = DemoUsers.seed(
        tmp_path / "users.db",
        [("analyst-1", "Test Analyst"), ("analyst-2", "Other Analyst"), (OFFICER, "Test Officer")],
        PASSWORD,
    )
    return TestClient(
        create_app(
            secret=SECRET, officers=frozenset({OFFICER}), pipeline=pipeline, mock_issuer=True, demo_users=users
        )
    )


def open_app(api):
    at = AppTest.from_file(str(UI), default_timeout=60)
    at.session_state["api_client"] = ApiClient(http=api)
    at.run()
    return at


def sign_in(at, user, password=PASSWORD):
    at.text_input[0].set_value(user)
    at.text_input[1].set_value(password)
    click(at, "Sign in")
    return at


@pytest.fixture
def app(api):
    return sign_in(open_app(api), "analyst-1")


@pytest.fixture
def officer_app(api):
    return sign_in(open_app(api), OFFICER)


def draft_9042(at):
    at.selectbox[0].select("ACC-9042")
    at.run()
    click(at, "Investigate and draft SAR")


def click(at, label):
    next(b for b in at.button if b.label == label or b.label == label).click()
    at.run()


def text(at):
    return " ".join(e.value for e in at.text)


def test_sign_in_page_is_shown_first_with_no_id_boxes_or_data(api):
    at = open_app(api)
    assert not at.exception
    assert at.title[0].value == "AML/KYC Investigation Assistant"
    assert [t.label for t in at.text_input] == ["User name", "Password"]
    assert at.text_input[1].proto.type == 1  # TextInput.PASSWORD
    assert not at.tabs and not at.dataframe and not at.sidebar.text_input


@pytest.mark.parametrize("user,password", [("analyst-1", "wrong"), ("nobody", PASSWORD)])
def test_bad_credentials_show_one_generic_message(api, user, password):
    at = sign_in(open_app(api), user, password)
    assert [e.value for e in at.error] == ["Incorrect user name or password"]
    assert not at.tabs


def test_sign_in_shows_name_and_role_and_the_four_tabs(app):
    assert not app.exception
    assert [t.label for t in app.tabs] == [
        "Findings", "Sanctions screening", "SAR drafts", "Customer onboarding (KYC)",
    ]
    side = " ".join(m.value for m in app.sidebar.markdown) + " ".join(c.value for c in app.sidebar.caption)
    assert "Test Analyst" in side and "Analyst" in side and "analyst-1" in side
    assert any(b.label == "Sign out" for b in app.sidebar.button)
    assert "Guardrails" not in " ".join(t.label for t in app.tabs)


def test_officer_sees_the_officer_role_from_the_server(officer_app):
    side = " ".join(m.value for m in officer_app.sidebar.markdown)
    assert "Compliance Officer" in side and "Test Officer" in side


def test_sign_out_returns_to_the_sign_in_page(app):
    next(b for b in app.sidebar.button if b.label == "Sign out").click()
    app.run()
    assert not app.tabs and [t.label for t in app.text_input] == ["User name", "Password"]


def test_screen_reports_when_the_api_is_unreachable():
    def refuse(request):
        raise httpx.ConnectError("refused")

    at = AppTest.from_file(str(UI), default_timeout=60)
    at.session_state["api_client"] = ApiClient(
        http=httpx.Client(base_url="http://api.invalid", transport=httpx.MockTransport(refuse))
    )
    at.run()
    sign_in(at, "analyst-1")
    assert not at.exception
    assert any("not reachable" in e.value for e in at.error)


def test_expired_session_returns_to_sign_in_with_a_notice(api):
    at = sign_in(open_app(api), "analyst-1")
    at.session_state["api_client"].token = "not-a-valid-token"
    at.run()
    assert not at.tabs and any("session has ended" in i.value for i in at.info)


def test_review_screen_lists_the_flagged_account(app):
    assert any(b.label == "Investigate and draft SAR" for b in app.button)
    assert "ACC-9042" in app.selectbox[0].options


def test_draft_shows_ai_label_hitl_flag_and_5ws_as_plain_text(app):
    draft_9042(app)
    assert not app.exception
    assert any("Awaiting officer" in m.value for m in app.markdown)
    shown = text(app)
    for label in ("Who:", "What:", "When:", "Where:", "Why:"):
        assert label in shown
    captions = " ".join(c.value for c in app.caption)
    assert "T001" in captions and "AI-generated" in captions
    assert app.json[0].value.find('"requires_compliance_hitl": true') >= 0


def test_analyst_has_no_approve_button_and_the_api_would_refuse_anyway(app, api):
    draft_9042(app)
    assert not {"Approve", "Reject", "Record as filed (internal)"} & {b.label for b in app.button}
    analyst_token = app.session_state["api_client"].token
    case_id = app.session_state["api_client"].list_cases()[0]["case_id"]
    r = api.post(f"/cases/{case_id}/approve", headers={"Authorization": f"Bearer {analyst_token}"})
    assert r.status_code == 403


def test_officer_edit_approve_file_flow(api):
    analyst = sign_in(open_app(api), "analyst-1")
    draft_9042(analyst)
    app = sign_in(open_app(api), OFFICER)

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

    case = app.session_state["api_client"].list_cases()[0]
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


def test_ui_has_no_guardrails_tab_and_no_role_picker():
    source = UI.read_text(encoding="utf-8")
    assert "render_guardrails" not in source and "Guardrails" not in source
    assert "mock-token" not in (UI.parent / "api_client.py").read_text(encoding="utf-8")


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


def test_analyst_view_shows_waiting_message(app):
    draft_9042(app)
    assert not app.exception
    assert any("Waiting for a Compliance Officer" in c.value for c in app.caption)


def test_case_stepper_marks_the_drafted_step_done_and_review_current(app):
    draft_9042(app)
    stepper = next(m.value for m in app.markdown if 'class="stepper"' in m.value)
    assert "\u2713 Drafted" in stepper and "step-current" in stepper


def test_erase_is_disabled_until_the_box_is_ticked(api):
    draft_9042(sign_in(open_app(api), "analyst-1"))
    app = sign_in(open_app(api), OFFICER)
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


def test_officer_edit_with_a_test_pan_is_refused_and_never_rendered(api):
    draft_9042(sign_in(open_app(api), "analyst-1"))
    app = sign_in(open_app(api), OFFICER)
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


def test_account_filter_narrows_the_findings_table(app):
    before = set(app.dataframe[0].value["Account"])
    assert len(before) > 1
    app.multiselect[0].select("ACC-9042")
    app.run()
    assert set(app.dataframe[0].value["Account"]) == {"ACC-9042"}


def _findings_table(at):
    return at.dataframe[0].value


def _screening_table(at):
    return next(d.value for d in at.dataframe if "Match" in d.value.columns)


def _multiselect_with_key(at, key):
    return next(m for m in at.multiselect if m.key == key)


def test_findings_list_has_more_than_the_seeded_two(app):
    table = _findings_table(app)
    assert len(table) >= 12
    assert table["Typology"].nunique() >= 5


def test_typology_filter_narrows_the_findings_table(app):
    total = len(_findings_table(app))
    app.multiselect[1].select("sanctions_match")
    app.run()
    shown = _findings_table(app)
    assert 0 < len(shown) < total
    assert shown["Typology"].nunique() == 1 and set(shown["Severity"]) == {"High"}


def test_severity_filter_narrows_the_findings_table(app):
    app.multiselect[2].select("medium")
    app.run()
    shown = _findings_table(app)
    assert len(shown) > 0 and set(shown["Severity"]) == {"Medium"}


def test_account_and_typology_filters_combine(app):
    app.multiselect[0].select("ACC-1177")
    app.multiselect[1].select("sanctions_near_match")
    app.run()
    shown = _findings_table(app)
    assert list(shown["Account"]) == ["ACC-1177"] and len(shown) == 1


def test_screening_filters_narrow_the_hits(app):
    assert len(_screening_table(app)) == 8
    _multiselect_with_key(app, "screen_account").select("ACC-1177")
    app.run()
    assert set(_screening_table(app)["Account"]) == {"ACC-1177"} and len(_screening_table(app)) == 3
    _multiselect_with_key(app, "screen_match").select("exact")
    app.run()
    shown = _screening_table(app)
    assert list(shown["Transaction"]) == ["T051"]


def test_evidence_sits_beside_the_narrative_and_lists_the_cited_transactions(app):
    draft_9042(app)
    evidence = next(d.value for d in app.dataframe if "Transaction" in d.value.columns and "Amount (USD)" in d.value.columns)
    assert {"T001", "T002"} <= set(evidence["Transaction"])
