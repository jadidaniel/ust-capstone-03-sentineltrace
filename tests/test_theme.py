"""The only HTML the UI renders comes from ui/theme.py, so it must escape everything."""

import re

import pytest

from ui import theme

HOSTILE = [
    '<img src=x onerror=alert(1)>',
    '<script>alert(1)</script>',
    '"><svg/onload=alert(1)>',
    "[click](javascript:alert(1))",
    "![x](https://evil.example/leak.png)",
]


@pytest.mark.parametrize("payload", HOSTILE)
def test_pill_escapes_text(payload):
    html = theme.pill(payload, "ok")
    inner = re.sub(r'^<span class="pill pill-ok">|</span>$', "", html)
    assert "<" not in inner and ">" not in inner
    assert html.startswith('<span class="pill pill-ok">') and html.endswith("</span>")


@pytest.mark.parametrize("payload", HOSTILE)
def test_pill_escapes_icon(payload):
    inner = re.sub(r'^<span class="pill pill-info">|</span>$', "", theme.pill("x", "info", payload))
    assert "<" not in inner and ">" not in inner


def test_unknown_tone_cannot_inject_a_class():
    html = theme.pill("x", 'ok" onmouseover="alert(1)')
    assert html == '<span class="pill pill-neutral">x</span>'


def test_nice_makes_field_names_readable():
    assert theme.nice("card_data_exposure") == "Card data exposure"
    assert theme.nice("structuring") == "Structuring"
    assert theme.nice("ach_in") == "ACH in"
    assert theme.nice("card_purchase") == "Card purchase"


def test_every_status_and_action_has_a_label_and_tone():
    statuses = {None, "pending_officer_approval", "approved", "rejected", "filed"}
    assert statuses == set(theme.STATUS_LABEL) == set(theme.STATUS_TONE)
    assert set(theme.STATUS_TONE.values()) <= set(theme.TONES)


def test_stepper_states_for_each_status():
    def states(status):
        return dict(theme.case_step_states(status))

    assert states("pending_officer_approval") == {
        "Drafted": "done", "Officer review": "current", "Approved": "todo", "Filed": "todo",
    }
    assert states("approved") == {"Drafted": "done", "Officer review": "done", "Approved": "done", "Filed": "current"}
    assert set(states("filed").values()) == {"done"}
    rejected = states("rejected")
    assert rejected["Rejected"] == "stopped" and rejected["Drafted"] == "done" and "Approved" not in rejected


def test_stepper_html_uses_only_fixed_classes():
    for status in (None, "pending_officer_approval", "approved", "filed", "rejected"):
        html = theme.stepper(status)
        classes = set(re.findall(r'class="([^"]+)"', html))
        allowed = {"stepper"} | {f"step step-{s}" for s in theme.STEP_STATES}
        assert classes <= allowed
        assert "\u2713 Drafted" in html or status is None


@pytest.mark.parametrize("payload", HOSTILE)
def test_subtitle_escapes_hostile_strings(payload):
    html = theme.subtitle(payload)
    inner = re.sub(r'^<p class="page-sub">|</p>$', "", html)
    assert "<" not in inner and ">" not in inner


def test_national_id_is_readable():
    assert theme.nice("national_id") == "National ID"


@pytest.mark.parametrize("payload", HOSTILE)
def test_user_card_and_case_heading_escape_hostile_strings(payload):
    for html in (theme.user_card(payload, payload, payload), theme.case_heading(payload, payload)):
        assert "<img" not in html and "<script" not in html and "<svg" not in html


def test_initials_use_at_most_two_words():
    assert theme.initials("Priya Raman") == "PR"
    assert theme.initials("analyst-1") == "A1"
    assert theme.initials("") == "?"


def test_severity_cells_are_styled_only_for_known_levels():
    assert "FDEBEA" in theme.severity_cell("High") and theme.severity_cell("Other") == ""
