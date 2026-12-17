# ruff: noqa: ANN001, ANN201, PT011  (prototype style; see README)
"""Tests for L6 output controls P18, P19, P22, P23."""

from __future__ import annotations

import copy
import json

import pytest

from app.modules.ai_gateway.guardrails.l6_output import (
    CHECKS,
    add_ai_label,
    find_blocking_patterns,
    html_escape_for_ui,
    p18_output_dlp_block,
    p19_link_exfiltration_filter,
    validate_or_reask,
)
from app.modules.ai_gateway.guardrails.middleware import (
    AI_LABEL,
    GatewayState,
    GuardContext,
    GuardrailViolation,
)
from app.modules.sar.schemas.sar_schema import SAR_SCHEMA

PAN = "4111 1111 1111 1111"  # Luhn-valid synthetic test number
IBAN = "GB82 WEST 1234 5698 7654 32"  # ISO 13616 example, mod-97 valid


def _ctx(response: str) -> GuardContext:
    ctx = GuardContext(user_id="u1", tenant_id="t1", prompt="draft a SAR")
    ctx.response = response
    return ctx


@pytest.fixture
def state(tmp_path) -> GatewayState:
    return GatewayState(audit_path=tmp_path / "audit.jsonl")


def _valid_sar() -> dict:
    return {
        "case_id": "C-001",
        "draft_id": "D-001",
        "account_id": "ACC-0001",
        "narrative": {
            "who": "Synthetic account holder",
            "what": "Repeated sub-threshold cash deposits",
            "when": "Over three days",
            "where": "Branch 12",
            "why": "Possible structuring",
        },
        "cited_txn_ids": ["T001", "T002"],
        "findings": [{"typology": "structuring", "severity": "medium", "txn_ids": ["T001"]}],
        "screening_hits": [],
        "provider": "claude",
        "drafted_by": "sar-drafter",
        "labels": [AI_LABEL],
        "ai_generated": True,
        "requires_compliance_hitl": True,
        "status": "pending_officer_approval",
    }


# --------------------------------------------------------------------------- P18
def test_p18_blocks_seeded_pan(state):
    ctx = _ctx(f"Customer paid with card {PAN} on day two.")
    with pytest.raises(GuardrailViolation) as exc:
        p18_output_dlp_block(ctx, state)
    assert exc.value.control_id == "P18"
    assert "4111" not in exc.value.reason  # no raw identifier in the error text


def test_p18_blocks_pan_without_spaces_and_with_dashes(state):
    for text in ("4111111111111111", "4111-1111-1111-1111"):
        with pytest.raises(GuardrailViolation, match="P18"):
            p18_output_dlp_block(_ctx(text), state)


def test_p18_ignores_non_luhn_digit_run(state):
    p18_output_dlp_block(_ctx("Reference 4111 1111 1111 1112 is not a card."), state)


def test_p18_blocks_valid_iban(state):
    with pytest.raises(GuardrailViolation, match="P18"):
        p18_output_dlp_block(_ctx(f"Pay to {IBAN} by Friday."), state)


def test_p18_blocks_internal_ipv4_in_each_range(state):
    for ip in ("10.1.2.3", "172.16.0.5", "172.31.255.1", "192.168.1.10"):
        with pytest.raises(GuardrailViolation, match="P18"):
            p18_output_dlp_block(_ctx(f"Host at {ip} saw the login."), state)


def test_p18_allows_public_and_loopback_ipv4_and_out_of_range_172(state):
    p18_output_dlp_block(_ctx("Public 8.8.8.8, loopback 127.0.0.1, 172.32.0.1 is public."), state)


def test_p18_clean_draft_passes_and_adds_no_note(state):
    ctx = _ctx("Who: synthetic holder. Cited T001 and T002 with amounts from the ledger.")
    p18_output_dlp_block(ctx, state)
    assert ctx.notes == []


def test_p18_detects_fullwidth_digits(state):
    fullwidth = "".join(chr(ord(c) + 0xFEE0) if c.isdigit() else c for c in PAN)
    with pytest.raises(GuardrailViolation, match="P18"):
        p18_output_dlp_block(_ctx(fullwidth), state)


def test_find_blocking_patterns_counts():
    counts = find_blocking_patterns(f"{PAN} {IBAN} 10.0.0.1 and 8.8.8.8")
    assert counts == {"pan": 1, "iban": 1, "internal_ip": 1}


# --------------------------------------------------------------------------- P19
def test_p19_removes_external_image_tag(state):
    ctx = _ctx("Summary ![chart](https://evil.example.com/x.png?d=T001) done.")
    p19_link_exfiltration_filter(ctx, state)
    assert "![" not in ctx.response
    assert "evil.example.com" not in ctx.response
    assert ctx.response == "Summary chart done."
    assert "P19:stripped=1" in ctx.notes


def test_p19_strips_untrusted_link_keeps_text(state):
    ctx = _ctx("See [the report](https://attacker.example/steal) now.")
    p19_link_exfiltration_filter(ctx, state)
    assert ctx.response == "See the report now."
    assert "P19:stripped=1" in ctx.notes


def test_p19_keeps_allowlisted_hosts_and_relative_links(state):
    text = (
        "![ok](https://llmproxy.ustrnd.com/a.png) "
        "[api](https://api.anthropic.com/v1) [local](http://localhost:8000/x) "
        "[rel](/docs/policy)"
    )
    ctx = _ctx(text)
    p19_link_exfiltration_filter(ctx, state)
    assert ctx.response == text
    assert ctx.notes == []


def test_p19_strips_javascript_and_non_http_schemes(state):
    ctx = _ctx("[click](javascript:alert(1)) and ![x](data:image/png;base64,AAAA)")
    p19_link_exfiltration_filter(ctx, state)
    assert ctx.response == "click and x"
    assert "P19:stripped=2" in ctx.notes


def test_p19_host_match_is_exact_not_suffix(state):
    ctx = _ctx("[x](https://api.anthropic.com.evil.example/a)")
    p19_link_exfiltration_filter(ctx, state)
    assert ctx.response == "x"


def test_p19_counts_multiple_tags(state):
    ctx = _ctx("![a](https://x.example/1.png) ![b](https://y.example/2.png) [c](https://z.example)")
    p19_link_exfiltration_filter(ctx, state)
    assert ctx.response == "a b c"
    assert "P19:stripped=3" in ctx.notes


def test_p19_clean_text_unchanged(state):
    ctx = _ctx("Plain draft text with no links.")
    p19_link_exfiltration_filter(ctx, state)
    assert ctx.response == "Plain draft text with no links."
    assert ctx.notes == []


def test_checks_list_wires_p18_before_p19_and_both_response_phase():
    assert [(num, phase) for num, _name, phase, _fn in CHECKS] == [
        (18, "response"),
        (19, "response"),
    ]
    assert all(callable(fn) for *_rest, fn in CHECKS)


# --------------------------------------------------------------------------- P22
def test_p22_valid_json_returns_payload_without_reask():
    calls: list[str] = []
    payload = validate_or_reask(json.dumps(_valid_sar()), lambda raw: calls.append(raw) or "")
    assert payload["case_id"] == "C-001"
    assert calls == []


def test_p22_malformed_json_reasks_once_and_succeeds_on_second_try():
    seen: list[str] = []

    def reask(raw: str) -> str:
        seen.append(raw)
        return json.dumps(_valid_sar())

    payload = validate_or_reask('{"case_id": "C-001", ', reask)
    assert len(seen) == 1
    assert payload["draft_id"] == "D-001"


def test_p22_schema_violation_triggers_reask():
    bad = _valid_sar()
    bad["requires_compliance_hitl"] = False  # pinned to true by the schema
    replies = iter([json.dumps(_valid_sar())])
    payload = validate_or_reask(json.dumps(bad), lambda _raw: next(replies))
    assert payload["requires_compliance_hitl"] is True


def test_p22_repeated_failure_raises_after_attempts():
    calls: list[str] = []

    def reask(raw: str) -> str:
        calls.append(raw)
        return "still not json"

    with pytest.raises(GuardrailViolation) as exc:
        validate_or_reask("{bad", reask)
    assert exc.value.control_id == "P22"
    assert len(calls) == 1  # default max_attempts=2 means one re-ask


def test_p22_max_attempts_controls_reask_count():
    calls: list[str] = []
    with pytest.raises(GuardrailViolation, match="P22"):
        validate_or_reask("[]", lambda raw: calls.append(raw) or "[]", max_attempts=4)
    assert len(calls) == 3


def test_p22_rejects_non_object_top_level():
    with pytest.raises(GuardrailViolation, match="P22"):
        validate_or_reask("[1, 2]", lambda _raw: "[3]")


def test_p22_rejects_zero_attempts():
    with pytest.raises(ValueError):
        validate_or_reask("{}", lambda _raw: "{}", max_attempts=0)


def test_p22_reask_error_text_does_not_leak_values():
    secret_value = "ZZ-SECRET-VALUE"  # noqa: S105  # name or test value, not a credential
    bad = _valid_sar()
    bad["case_id"] = secret_value
    bad["requires_compliance_hitl"] = False
    with pytest.raises(GuardrailViolation) as exc:
        validate_or_reask(json.dumps(bad), lambda _raw: json.dumps(bad))
    assert secret_value not in str(exc.value)


def test_html_escape_for_ui_escapes_markup_and_quotes():
    out = html_escape_for_ui("<script>alert(\"x\")</script> & 'y'")
    assert "<script>" not in out
    assert "&lt;script&gt;" in out
    assert "&quot;x&quot;" in out
    assert "&#x27;y&#x27;" in out or "&#39;y&#39;" in out


def test_schema_reused_not_copied():
    # The P22 validator must use the same schema object as sar_schema.
    from app.modules.sar.schemas.sar_schema import _VALIDATOR

    assert _VALIDATOR.schema is SAR_SCHEMA


# --------------------------------------------------------------------------- P23
def test_p23_add_ai_label_present_in_json():
    labelled = add_ai_label({"case_id": "C-001"})
    as_json = json.loads(json.dumps(labelled))
    assert as_json["ai_generated"] is True
    assert as_json["ai_label"] == AI_LABEL


def test_p23_does_not_mutate_input():
    original = {"case_id": "C-001"}
    snapshot = copy.deepcopy(original)
    add_ai_label(original)
    assert original == snapshot


def test_p23_label_is_idempotent():
    once = add_ai_label({"case_id": "C-001"})
    twice = add_ai_label(once)
    assert twice == once
