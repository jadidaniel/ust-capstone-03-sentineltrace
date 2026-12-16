"""PreToolUse masking hook and PostToolUse audit hook (FR-04, FR-09, guardrail #24)."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from app.audit import configure_from_env, reset_tracing
from app.hooks import mask_value, post_tool_use, pre_tool_use

ROOT = Path(__file__).resolve().parent.parent
CARD = "4111 1111 1111 1111"  # payment-scheme test card


def event(tool_input=None, tool="mcp__ledger_db__read_query", **extra):
    return json.dumps({"tool_name": tool, "tool_input": tool_input, "session_id": "sess-1234567890", **extra})


# ------------------------------------------------------------------ pre hook
def test_clean_input_is_allowed():
    assert pre_tool_use(event({"query": "SELECT txn_id FROM txns WHERE account_id = 'ACC-9042'"})) == (0, "")


@pytest.mark.parametrize(
    "raw",
    [CARD, "123-45-6789", "2345 6789 0124", "GB82 WEST 1234 5698 7654 32", "sk-abcdefghijklmnop1234"],
)
def test_each_identifier_type_blocks_and_is_masked_in_the_reason(raw):
    code, message = pre_tool_use(event({"query": f"SELECT * FROM txns WHERE memo = '{raw}'"}))
    assert code == 2
    assert "[REDACTED:" in message
    assert "".join(ch for ch in raw if ch.isalnum()) not in "".join(ch for ch in message if ch.isalnum())


def test_nested_inputs_are_scanned():
    code, message = pre_tool_use(event({"args": [{"filters": {"memo": CARD}}]}, tool="mcp__other__search"))
    assert code == 2 and "1 unmasked" in message


def test_hook_fails_closed_on_garbage_input():
    for bad in ("", "not json", "[1, 2", '{"tool_input": '):
        code, message = pre_tool_use(bad)
        assert code == 2 and "failed closed" in message


def test_mask_value_preserves_structure_and_counts():
    masked, n = mask_value({"a": [CARD, "ok", 7], "b": {"c": "123-45-6789"}})
    assert n == 2 and masked["a"][1:] == ["ok", 7] and masked["b"]["c"] == "[REDACTED:SSN]"


# ------------------------------------------------------------------ post hook
def read_spans(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_post_hook_writes_a_span_with_case_and_actor(tmp_path):
    env = {"AUDIT_SPAN_FILE": str(tmp_path / "spans.jsonl"), "SENTINEL_CASE_ID": "case-9", "SENTINEL_ACTOR": "officer-1"}
    code, message = post_tool_use(event({"query": "SELECT 1"}, tool_response="1 row"), env)
    assert (code, message) == (0, "")
    (span,) = read_spans(tmp_path / "spans.jsonl")
    assert span["name"] == "hook.tool_call"
    assert span["attributes"]["case.id"] == "case-9" and span["attributes"]["actor.id"] == "officer-1"
    assert span["attributes"]["tool"] == "mcp__ledger_db__read_query"
    assert span["attributes"]["unmasked_in_output"] == 0


def test_post_hook_defaults_case_to_the_session(tmp_path):
    env = {"AUDIT_SPAN_FILE": str(tmp_path / "spans.jsonl")}
    post_tool_use(event({}, tool_response="ok"), env)
    (span,) = read_spans(tmp_path / "spans.jsonl")
    assert span["attributes"]["case.id"] == "session-sess-1234567"
    assert span["attributes"]["actor.id"] == "claude-code-session"


def test_post_hook_flags_unmasked_output_without_logging_values(tmp_path):
    env = {"AUDIT_SPAN_FILE": str(tmp_path / "spans.jsonl")}
    code, message = post_tool_use(event({}, tool_response=[{"type": "text", "text": f"memo {CARD}"}]), env)
    assert code == 2 and "1 unmasked" in message and "4111" not in message
    (span,) = read_spans(tmp_path / "spans.jsonl")
    assert span["attributes"]["unmasked_in_output"] == 1
    assert "4111" not in json.dumps(span)


def test_post_hook_fails_closed(tmp_path):
    code, message = post_tool_use("not json", {"AUDIT_SPAN_FILE": str(tmp_path / "s.jsonl")})
    assert code == 2 and "failed closed" in message


def test_configure_from_env_appends_json_lines(tmp_path):
    from app.audit import audit_span

    target = str(tmp_path / "logs" / "spans.jsonl")
    assert configure_from_env({"AUDIT_SPAN_FILE": target}) == target
    try:
        with audit_span("unit.test", case_id="c1", actor="a1", count=3):
            pass
    finally:
        reset_tracing()
    (span,) = read_spans(Path(target))
    assert span["attributes"] == {"case.id": "c1", "actor.id": "a1", "count": 3}


# ------------------------------------------------------------------ as real subprocesses
def run_script(name: str, stdin: str, env_extra: dict | None = None) -> subprocess.CompletedProcess:
    import os

    return subprocess.run(
        [sys.executable, str(ROOT / "scripts" / name)],
        input=stdin, capture_output=True, text=True, timeout=60, env={**os.environ, **(env_extra or {})},
    )


def test_mask_script_exit_codes():
    assert run_script("mask_pci_pii.py", event({"query": "SELECT 1"})).returncode == 0
    blocked = run_script("mask_pci_pii.py", event({"query": f"SELECT * FROM txns WHERE memo = '{CARD}'"}))
    assert blocked.returncode == 2 and "4111" not in blocked.stderr and "[REDACTED:CARD]" in blocked.stderr
    assert run_script("mask_pci_pii.py", "garbage").returncode == 2


def test_audit_script_writes_span_and_flags_leaks(tmp_path):
    env = {"AUDIT_SPAN_FILE": str(tmp_path / "spans.jsonl"), "SENTINEL_CASE_ID": "case-s"}
    ok = run_script("audit_tool_call.py", event({}, tool_response="fine"), env)
    assert ok.returncode == 0, ok.stderr
    leak = run_script("audit_tool_call.py", event({}, tool_response=CARD), env)
    assert leak.returncode == 2 and "4111" not in leak.stderr
    assert [s["attributes"]["case.id"] for s in read_spans(tmp_path / "spans.jsonl")] == ["case-s", "case-s"]


# ------------------------------------------------------------------ sql guard (P13)
@pytest.mark.parametrize(
    "query",
    ["DROP TABLE txns", "SELECT 1 FROM txns; DELETE FROM txns", "SELECT * FROM users", "PRAGMA table_info(txns)"],
)
def test_pre_hook_blocks_bad_read_query(query):
    code, message = pre_tool_use(event({"query": query}))
    assert code == 2 and "sql_guard" in message


def test_pre_hook_guard_only_applies_to_read_query():
    assert pre_tool_use(event({"query": "DROP TABLE txns"}, tool="mcp__other__thing")) == (0, "")


def test_pre_hook_read_query_without_query_fails_closed():
    assert pre_tool_use(event({}))[0] == 2
