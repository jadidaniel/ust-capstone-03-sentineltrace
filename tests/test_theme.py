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


# --------------------------------------------------------------------------- revamp components
def _inner_text_has_no_markup(html: str) -> bool:
    """True when, after dropping the tags theme.py itself emits, no angle bracket remains."""
    stripped = re.sub(r'</?(?:div|span|dl|dt|dd|p)(?: (?:class|role)="[a-z -]+")*>', "", html)
    return "<" not in stripped and ">" not in stripped


@pytest.mark.parametrize("payload", HOSTILE)
def test_new_html_helpers_escape_hostile_strings(payload):
    outputs = [
        theme.callout("warn", payload, payload),
        theme.empty_state(payload, payload),
        theme.section_label(payload),
        theme.kv_list([(payload, payload)]),
        theme.working_notice(payload),
        theme.case_summary(payload, payload, theme.status_pill("approved"), theme.severity_pill("high"), [(payload, payload)]),
        theme.severity_pill(payload),
    ]
    for html in outputs:
        assert _inner_text_has_no_markup(html), html


def test_callout_class_allowlist():
    for tone in (*theme.TONES, "bad", 'ok" onclick="x'):
        html = theme.callout(tone, "t", "b")
        classes = set(re.findall(r'class="([^"]+)"', html))
        allowed = {f"callout callout-{t}" for t in theme.TONES} | {"callout-title", "callout-body"}
        assert classes <= allowed
    assert theme.callout("bad", "t").startswith('<div class="callout callout-neutral">')


def test_empty_state_class_allowlist():
    classes = set(re.findall(r'class="([^"]+)"', theme.empty_state("a", "b")))
    assert classes == {"empty", "empty-title", "empty-body"}
    assert "empty-body" not in theme.empty_state("a")


def test_case_summary_class_allowlist_and_content():
    html = theme.case_summary("C-1", "ACC-9042", theme.status_pill(None), theme.severity_pill("high"), [("Provider", "claude")])
    classes = set(re.findall(r'class="([^"]+)"', html))
    allowed = {"case-head", "case-title", "case-pills", "kv", "kv-k", "kv-v", "pill pill-neutral", "pill pill-danger"}
    assert classes <= allowed
    assert "Case C-1 \u00b7 account ACC-9042" in html and "Provider" in html and "No draft yet" in html


def test_pills_for_status_and_severity():
    assert theme.severity_pill("high") == '<span class="pill pill-danger">High</span>'
    assert theme.severity_pill("medium") == '<span class="pill pill-warn">Medium</span>'
    assert theme.severity_pill("zzz") == '<span class="pill pill-neutral">Zzz</span>'
    assert theme.status_pill("pending_officer_approval") == '<span class="pill pill-warn">Awaiting officer review</span>'
    assert theme.status_pill("approved", filed=True) == '<span class="pill pill-info">Filed</span>'
    assert theme.status_pill("unknown") == '<span class="pill pill-neutral">No draft yet</span>'


def test_status_cell_styles_every_label_and_ignores_others():
    for label in theme.STATUS_LABEL.values():
        assert theme.status_cell(label)
    assert theme.status_cell("Approved") != theme.status_cell("Rejected")
    assert theme.status_cell("other") == ""


def test_sort_findings_orders_by_severity_then_account():
    rows = [
        {"account_id": "B", "severity": "low"},
        {"account_id": "C", "severity": "high"},
        {"account_id": "A", "severity": "medium"},
        {"account_id": "A", "severity": "high"},
        {"account_id": "Z", "severity": "weird"},
    ]
    out = theme.sort_findings(rows)
    assert [(r["account_id"], r["severity"]) for r in out] == [
        ("A", "high"), ("C", "high"), ("A", "medium"), ("B", "low"), ("Z", "weird"),
    ]
    assert rows[0]["account_id"] == "B"  # input untouched
    assert theme.SEVERITY_ORDER == {"high": 0, "medium": 1, "low": 2}


def test_show_helpers_render_through_markdown(monkeypatch):
    calls = []
    monkeypatch.setattr(theme.st, "markdown", lambda body, **kw: calls.append((body, kw)))
    theme.show_callout("ok", "t")
    theme.show_empty_state("t")
    theme.show_section_label("t")
    theme.show_case_summary("C", "A", "", "", [])
    theme.show_working("w")

    class Slot:
        def markdown(self, body, **kw):
            calls.append((body, kw))

    theme.show_working("w", Slot())
    assert len(calls) == 6 and all(kw == {"unsafe_allow_html": True} for _, kw in calls)


def _lum(hex_color: str) -> float:
    rgb = [int(hex_color.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def _ratio(a: str, b: str) -> float:
    hi, lo = sorted((_lum(a), _lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


TONE_PAIRS = {
    "ok": ("#17633F", "#E6F4EC"),
    "info": ("#1E40AF", "#E8EFFD"),
    "warn": ("#8A5A00", "#FFF3DC"),
    "danger": ("#A12A22", "#FDEBEA"),
    "neutral": ("#475467", "#EEF1F5"),
}


@pytest.mark.parametrize("tone", TONE_PAIRS)
def test_tone_pairs_meet_wcag_aa(tone):
    fg, bg = TONE_PAIRS[tone]
    assert _ratio(fg, bg) >= 4.5
    assert f"background: {bg}; color: {fg};" in theme.CSS  # the CSS really uses the checked pair


@pytest.mark.parametrize("fg,bg", [
    ("#1F2937", "#FFFFFF"), ("#667085", "#FFFFFF"), ("#FFFFFF", "#1D4ED8"),
    ("#D6DEEC", "#14213D"), ("#9DB0D6", "#14213D"), ("#9DB0D6", "#1B2C50"), ("#14213D", "#F4F6F9"),
])
def test_text_tokens_meet_wcag_aa(fg, bg):
    assert _ratio(fg, bg) >= 4.5


def test_input_border_and_focus_ring_meet_3_to_1():
    assert _ratio("#8A94A6", "#FFFFFF") >= 3.0
    assert _ratio("#1D4ED8", "#FFFFFF") >= 3.0 and _ratio("#9DB4FF", "#14213D") >= 3.0


def test_css_keeps_accessibility_rules():
    assert ":focus-visible" in theme.CSS and "prefers-reduced-motion: reduce" in theme.CSS
    assert "outline: none" not in theme.CSS and "min-width: 10rem" in theme.CSS


def test_inject_login_is_style_only(monkeypatch):
    calls = []
    monkeypatch.setattr(theme.st, "markdown", lambda body, **kw: calls.append(body))
    theme.inject_login()
    assert calls and calls[0].startswith("<style>") and "<script" not in calls[0]
    assert ".login-wordmark" in calls[0] and ".login-note" in calls[0] and ".login-title" in calls[0]
