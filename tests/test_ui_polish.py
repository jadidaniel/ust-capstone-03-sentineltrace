"""UI polish and the 5W re-ask: readable tables, red KYC alert, customer card, needs-revision drafts.

Offline: fake routers, the seeded synthetic ledger, a throwaway user database.
"""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.agents import InvestigationPipeline
from app.api import create_app
from app.demo_users import DemoUsers
from app.guardrails.middleware import GatewayState
from app.sar_assistant import RETRY_SUFFIX
from tests.test_ui import (  # noqa: F401  (api is a fixture the tests below use)
    NARRATIVE,
    OFFICER,
    PASSWORD,
    api,
    app,
    click,
    draft_9042,
    fill_document_if_required,
    kyc_app,
    open_app,
    sign_in,
    widget,
)
from ui import theme

NO_WHY = NARRATIVE.replace(" Why: the repeated deposits sit just under the reporting threshold.", "")


class ScriptedRouter:
    """Returns each scripted text in turn (the last repeats) and records every prompt it was sent."""

    claude_model = "claude-sonnet-5-gama"

    def __init__(self, *texts):
        self.texts, self.sent = list(texts), []

    def chat(self, messages, system=None, max_tokens=1024):
        self.sent.append(messages[0]["content"])
        text = self.texts[min(len(self.sent), len(self.texts)) - 1]
        return SimpleNamespace(text=text, provider="claude", fallback_used=False, fallback_reason=None)


def make_api(tmp_path, router):
    pipeline = InvestigationPipeline(
        router=router,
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
            secret="ui-test-secret-at-least-32-chars-long",
            officers=frozenset({OFFICER}),
            pipeline=pipeline,
            mock_issuer=True,
            demo_users=users,
        )
    )


def token(client, user):
    body = client.post("/auth/login", json={"username": user, "password": PASSWORD}).json()
    return {"Authorization": f"Bearer {body['access_token']}"}


def post_case(client, user="analyst-1"):
    return client.post("/cases", json={"account_id": "ACC-9042"}, headers=token(client, user))


def frames(at):
    return [d.value for d in at.dataframe]


def frame_with(at, column):
    return next(f for f in frames(at) if column in f.columns)


# ------------------------------------------------------------------ 5W re-ask and needs-revision (point 6)
def test_a_draft_missing_a_w_is_asked_again_once_and_then_accepted(tmp_path):
    router = ScriptedRouter(NO_WHY, NARRATIVE)
    response = post_case(make_api(tmp_path, router))
    assert response.status_code == 201
    assert len(router.sent) == 2
    assert RETRY_SUFFIX.format(missing="why").strip() in router.sent[1]
    assert RETRY_SUFFIX.strip()[:20] not in router.sent[0]


def test_a_draft_that_stays_incomplete_is_kept_read_only_and_never_approvable(tmp_path):
    router = ScriptedRouter(NO_WHY)
    client = make_api(tmp_path, router)
    response = post_case(client)
    assert response.status_code == 400 and "missing 5W section(s): why" in response.json()["detail"]
    assert len(router.sent) == 2  # exactly one re-ask, no loop
    kept = client.get("/draft-failures", headers=token(client, "analyst-1")).json()
    assert len(kept) == 1
    item = kept[0]
    assert item["status"] == "needs_revision" and item["missing"] == ["why"]
    assert set(item["sections"]) == {"who", "what", "when", "where"}
    assert item["requires_compliance_hitl"] is True
    # It is not a case: nothing to approve, export or file.
    assert client.get("/cases", headers=token(client, OFFICER)).json() == []
    for action in ("approve", "file"):
        assert client.post(f"/cases/{item['case_id']}/{action}", headers=token(client, OFFICER)).status_code == 404
    assert client.get(f"/cases/{item['case_id']}/export", headers=token(client, OFFICER)).status_code == 404


def test_other_hard_failures_are_not_retried_or_kept(tmp_path):
    router = ScriptedRouter(NARRATIVE + " Also T999.")
    client = make_api(tmp_path, router)
    assert post_case(client).status_code == 400
    assert len(router.sent) == 1
    assert client.get("/draft-failures", headers=token(client, "analyst-1")).json() == []


def test_failures_are_visible_to_the_drafter_and_officers_only_and_can_be_dismissed(tmp_path):
    client = make_api(tmp_path, ScriptedRouter(NO_WHY))
    post_case(client)
    case_id = client.get("/draft-failures", headers=token(client, "analyst-1")).json()[0]["case_id"]
    assert client.get("/draft-failures", headers=token(client, "analyst-2")).json() == []
    assert len(client.get("/draft-failures", headers=token(client, OFFICER)).json()) == 1
    assert client.get("/draft-failures").status_code == 401
    assert client.delete(f"/draft-failures/{case_id}", headers=token(client, "analyst-2")).status_code == 404
    assert client.delete(f"/draft-failures/{case_id}", headers=token(client, "analyst-1")).status_code == 200
    assert client.get("/draft-failures", headers=token(client, "analyst-1")).json() == []


def test_a_good_regenerated_draft_clears_the_failure(tmp_path):
    router = ScriptedRouter(NO_WHY, NO_WHY, NARRATIVE)
    client = make_api(tmp_path, router)
    assert post_case(client).status_code == 400
    assert len(client.get("/draft-failures", headers=token(client, "analyst-1")).json()) == 1
    assert post_case(client).status_code == 201
    assert client.get("/draft-failures", headers=token(client, "analyst-1")).json() == []


def test_failure_text_is_what_the_guardrails_released_not_raw_input(tmp_path):
    text = NO_WHY + " Card 4111 1111 1111 1111."
    client = make_api(tmp_path, ScriptedRouter(text))
    response = post_case(client)
    kept = client.get("/draft-failures", headers=token(client, "analyst-1")).json()
    assert response.status_code == 400
    assert "4111 1111 1111 1111" not in response.text and "4111 1111 1111 1111" not in str(kept)


def test_ui_shows_a_needs_revision_card_with_regenerate_and_no_approve(tmp_path):
    router = ScriptedRouter(NO_WHY, NO_WHY, NARRATIVE)
    client = make_api(tmp_path, router)
    at = sign_in(open_app(client), "analyst-1")
    draft_9042(at)
    assert not at.exception
    shown = " ".join(m.value for m in at.markdown)
    assert "Needs revision" in shown and "pill-danger" in shown and "Why: missing" in shown
    labels = [b.label for b in at.button]
    assert "Regenerate draft" in labels and "Dismiss" in labels
    assert "Approve" not in labels
    click(at, "Regenerate draft")  # third scripted text is complete
    assert not at.exception
    assert "Needs revision" not in " ".join(m.value for m in at.markdown)
    assert any("Case " in m.value for m in at.markdown)


# ------------------------------------------------------------------ login page does not linger (point 1)
def test_nothing_of_the_sign_in_page_or_loading_notice_stays_after_sign_in(api):
    at = sign_in(open_app(api), "analyst-1")
    assert not at.exception
    assert not any(b.label == "Sign in" for b in at.button)
    assert not any(t.label == "User name" for t in at.text_input)
    assert not any("Loading your workspace" in m.value or "Signing you in" in m.value for m in at.markdown)
    assert len(at.tabs) == 4


# ------------------------------------------------------------------ transactions table (point 3)
def test_masked_transactions_use_readable_headers_and_show_every_account_by_default(app):
    table = frame_with(app, "Transaction ID")
    assert list(table.columns)[:6] == ["Transaction ID", "Date", "Account", "Counterparty", "Type", "Amount (USD)"]
    assert not {"txn_id", "account_id", "amount_usd", "txn_type"} & set(table.columns)
    assert "Card purchase" in set(table["Type"])
    assert not any(m.key == "txn_account" for m in app.multiselect)  # no separate account filter any more
    assert len(set(table["Account"])) > 1
    assert any("Select a row above" in c.value for c in app.caption)


def test_selecting_a_findings_row_shows_only_that_accounts_transactions(app):
    findings = frame_with(app, "Typology")
    account = findings.iloc[0]["Account"]
    everything = len(frame_with(app, "Transaction ID"))
    app.session_state["findings_grid"] = {"selection": {"rows": [0], "columns": [], "cells": []}}
    app.run()
    assert not app.exception
    narrowed = frame_with(app, "Transaction ID")
    assert set(narrowed["Account"]) == {account} and 0 < len(narrowed) < everything
    assert any(account in c.value and f"of {everything} transactions" in c.value for c in app.caption)
    app.session_state["findings_grid"] = {"selection": {"rows": [], "columns": [], "cells": []}}
    app.run()
    assert len(frame_with(app, "Transaction ID")) == everything


# ------------------------------------------------------------------ findings and screening agree (point 4)
def test_findings_list_high_first_and_name_the_sanctions_entry_matched(app):
    table = frame_with(app, "Typology")
    severities = list(table["Severity"])
    assert severities == sorted(severities, key=["High", "Medium", "Low"].index)
    sanctions = table[table["Typology"].str.startswith("Sanctions")]
    assert not sanctions.empty and sanctions["Summary"].str.contains(" matched ").all()


def test_screening_tab_has_a_date_and_says_the_findings_tab_groups_the_same_hits(app):
    hits = frame_with(app, "List entry")
    assert "Date" in hits.columns
    assert any("groups the same hits by account" in c.value for c in app.caption)


# ------------------------------------------------------------------ export (point 8)
def test_pending_draft_shows_the_officer_a_locked_export_then_a_download_after_approval(api):
    analyst = sign_in(open_app(api), "analyst-1")
    draft_9042(analyst)
    officer = sign_in(open_app(api), OFFICER)
    locked = next(b for b in officer.button if b.label == "Export SAR (available after approval)")
    assert locked.disabled
    click(officer, "Approve")
    assert not any(b.label == "Export SAR (available after approval)" for b in officer.button)
    assert any(d.label == "Export approved SAR" for d in officer.get("download_button"))


# ------------------------------------------------------------------ KYC alert and customer card (points 9, 10)
def screen_alias_customer(api):
    app = kyc_app(api)
    widget(app.text_input, "Full name").set_value("Ilse M. Kantor")
    widget(app.text_input, "Mobile number (stored masked)").set_value("+91 98765 43210")
    widget(app.selectbox, "Country").select("IN")
    fill_document_if_required(app)
    click(app, "Screen customer")
    assert not app.exception
    return app


def test_kyc_alert_is_a_red_banner_and_the_alerting_attribute_card_is_red(api):
    app = screen_alias_customer(api)
    html = " ".join(m.value for m in app.markdown)
    assert "alert-banner" in html and "manual review required" in html
    assert "attr-card attr-alert" in html and "pill-danger" in html
    assert not any(w.value.startswith("Alert:") for w in app.warning)  # no more amber box


def test_customer_record_is_a_labelled_card_with_the_masked_mobile_and_no_raw_json(api):
    app = screen_alias_customer(api)
    html = " ".join(m.value for m in app.markdown)
    assert "cust-grid" in html and "Mobile (masked)" in html and "Document" in html
    assert "98765" not in html and "98765 43210" not in html
    assert not app.json  # no raw JSON anywhere on the KYC screen
    assert not [e.label for e in app.expander if "JSON" in e.label or "Technical" in e.label]


# ------------------------------------------------------------------ theme helpers escape their input
def test_alert_banner_card_and_detail_grid_escape_html():
    bad = "<script>alert(1)</script>"
    for html in (
        theme.alert_banner(bad, bad),
        theme.attribute_card(bad, bad, True, [bad]),
        theme.detail_card([(bad, bad)]),
    ):
        assert "<script>" not in html and "&lt;script&gt;" in html


def test_attribute_card_tone_follows_the_alert_flag_and_blank_values_show_a_dash():
    assert "attr-alert" in theme.attribute_card("Name", "Match", True, []) and "pill-danger" in theme.attribute_card("Name", "Match", True, [])
    clear = theme.attribute_card("Name", "No match", False, [])
    assert "attr-alert" not in clear and "pill-ok" in clear
    assert "—" in theme.detail_card([("Address", "")])
