"""UI tests: run the real Streamlit script in-process (no servers needed).

Every test runs against the mock API and against the draft real API (fake router, no live LLM).
"""

from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from tests.test_api_contract import real_client
from ui import api_client, mock_api

APP = str(Path(__file__).resolve().parent.parent / "ui" / "streamlit_app.py")
INVESTIGATOR = "analyst-1 (Investigator, ACC-9042)"
OFFICER = "officer-1 (Compliance Officer)"
CASE = "CASE-ACC-9042"


@pytest.fixture(params=["mock", "real"])
def mock_backend(request, monkeypatch, tmp_path):
    """The backend under test (name kept so the tests read the same for both APIs)."""
    if request.param == "mock":
        mock_api.reset_state()
        client = TestClient(mock_api.app)
    else:
        client = real_client(tmp_path)
    client.backend = request.param
    monkeypatch.setattr(api_client, "make_client", lambda: client)
    return client


def start(user: str = INVESTIGATOR, case: str | None = None, view: str = "SAR draft") -> AppTest:
    at = AppTest.from_file(APP, default_timeout=30).run()
    if user != INVESTIGATOR:
        at.sidebar.selectbox[0].set_value(user).run()
    if case:
        at.sidebar.radio[0].set_value(case).run()
    return goto(at, view)


def goto(at: AppTest, view: str) -> AppTest:
    return at.radio(key="view").set_value(view).run()


def button(at: AppTest, label: str):
    matches = [b for b in at.button if b.label == label]
    assert matches, f"no button {label!r}; have {[b.label for b in at.button]}"
    return matches[0]


def texts(elements) -> str:
    """Joined element text, with the UI's markdown escaping (backslashes) removed."""
    return " ".join(str(e.value) for e in elements).replace("\\", "")


def investigate_via_api(client, outage=False):
    r = client.post(
        f"/cases/{CASE}/investigate",
        headers={"Authorization": "Bearer mock-investigator-1"},
        params={"simulate_outage": "true"} if outage else None,
    )
    assert r.status_code == 200


def test_investigator_runs_investigation_but_cannot_decide(mock_backend):
    at = start(view="Evidence")
    assert not at.exception
    assert at.title[0].value == "ACC-9042"
    assert "Structuring" in at.dataframe[0].value["Typology"].tolist()
    goto(at, "SAR draft")

    button(at, "Run investigation").click().run()
    assert not at.exception
    assert "AI-generated" in texts(at.markdown)  # status pill
    assert "Provider: Claude" in texts(at.markdown)
    assert "Grounded" in texts(at.markdown)
    assert "AI-generated content" in texts(at.caption)  # full label text
    assert "Waiting for a Compliance Officer" in texts(at.info)
    assert all(t.disabled for t in at.text_area)
    labels = {b.label for b in at.button}
    assert not labels & {"Approve", "Save edits & approve", "Reject", "File SAR"}


def test_outage_toggle_is_shown_only_on_the_mock(mock_backend):
    at = start()
    assert bool(at.sidebar.toggle) == (mock_backend.backend == "mock")


def test_simulated_outage_shows_fallback_badge(mock_backend):
    if mock_backend.backend != "mock":
        pytest.skip("the outage toggle only exists on the mock API")
    at = start()
    at.sidebar.toggle[0].set_value(True).run()
    button(at, "Run investigation").click().run()
    assert "Fallback: Ollama" in texts(at.warning)


def test_officer_approves_and_files(mock_backend):
    investigate_via_api(mock_backend)
    at = start(OFFICER, CASE)
    assert not any(t.disabled for t in at.text_area)

    button(at, "Approve").click().run()
    assert "SAR approved" in texts(at.success)

    button(at, "File SAR").click().run()
    assert not at.exception
    assert "AI-generated" in at.text_area[-1].value
    assert "Approved by: officer-1" in at.text_area[-1].value


def test_officer_rejects(mock_backend):
    investigate_via_api(mock_backend)
    at = start(OFFICER, CASE)
    button(at, "Reject").click().run()
    assert "SAR rejected" in texts(at.success)
    assert "rejected" in texts(at.info)


def test_ungrounded_edit_is_refused_with_message(mock_backend):
    investigate_via_api(mock_backend)
    at = start(OFFICER, CASE)
    at.text_area[1].set_value("Four deposits of $95,000.00 (T001, T999).")  # "what"
    button(at, "Save edits & approve").click().run()
    assert "Request refused (422)" in texts(at.error)


def test_links_and_images_in_narrative_are_not_rendered(mock_backend):
    investigate_via_api(mock_backend)
    at = start(OFFICER, CASE)
    payload = "Deposits of $9,800.00 (T001). ![x](https://evil.example/leak.png)"
    at.text_area[1].set_value(payload)
    button(at, "Save edits & approve").click().run()
    assert not at.exception
    assert payload in texts(at.text_area)  # shown as plain text
    rendered = texts(at.markdown) + texts(at.caption) + texts(at.info) + texts(at.success)
    assert "evil.example" not in rendered


def test_audit_trail_lists_actions(mock_backend):
    investigate_via_api(mock_backend)
    at = start(OFFICER, CASE)
    button(at, "Approve").click().run()
    goto(at, "Audit trail")
    audit = at.dataframe[-1].value
    assert {"Ran investigation", "Approved"} <= set(audit["Action"])
    assert {"Who", "Role", "When", "Details"} <= set(audit.columns)


def test_tables_use_readable_headers_not_field_names(mock_backend):
    at = start(view="Evidence")
    headers = [c for df in at.dataframe for c in df.value.columns]
    assert headers, "no tables rendered"
    assert not [h for h in headers if "_" in h or h != h.strip() or h.islower()], headers


def test_summary_cards_show_flagged_totals(mock_backend):
    at = start(view="Evidence")
    cards = {m.label: m.value for m in at.metric}
    assert cards["Flagged transactions"] == "4"
    assert cards["Flagged amount"] == "$39,200.00"
    assert cards["Typologies"] == "1"
    assert cards["Sanctions / PEP hits"] == "0"


def test_status_pill_tracks_the_draft(mock_backend):
    at = start(view="Evidence")
    assert "SAR: No draft yet" in texts(at.markdown)
    investigate_via_api(mock_backend)
    at = start(view="Evidence")
    assert "SAR: Awaiting officer" in texts(at.markdown)


def test_backend_down_shows_error(monkeypatch):
    monkeypatch.setattr(
        api_client, "make_client", lambda: httpx.Client(base_url="http://127.0.0.1:9", timeout=2)
    )
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert "Backend unreachable" in texts(at.error)
