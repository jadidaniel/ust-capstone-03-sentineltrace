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
