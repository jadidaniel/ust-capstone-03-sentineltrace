"""/investigate-txn CLI and the masked ledger mirror for the ledger_db MCP server."""

import csv
import io
import json
import sqlite3
from types import SimpleNamespace

import pytest

from app.cli import BANNER, main
from app.guardrails.middleware import CARD_RE, luhn_ok
from app.aml_engine import TXN_CSV
from app.ledger_mirror import COLUMNS, build_ledger_db
from app.llm_router import LLMRouterError
from app.sar_schema import validate_sar

from app.aml_engine import TXN_CSV

NARRATIVE = (
    "Who: account ACC-9042 held by the customer. "
    "What: four cash deposits of $9,800.00 (T001, T002, T003, T004) totalling $39,200.00. "
    "When: 2026-11-02 to 2026-11-05. Where: branch and ATM. Why: just under the reporting threshold."
)


class FakeRouter:
    claude_model = "claude-sonnet-5-gama"

    def __init__(self, text=NARRATIVE, error=None):
        self.text, self.error, self.calls = text, error, 0

    def chat(self, messages, system=None, max_tokens=1024):
        self.calls += 1
        if self.error:
            raise self.error
        return SimpleNamespace(text=self.text, provider="claude", fallback_used=False, fallback_reason=None)


@pytest.fixture(autouse=True)
def isolated_audit(tmp_path, monkeypatch):
    monkeypatch.setenv("AUDIT_LOG_PATH", str(tmp_path / "audit.jsonl"))


def run(argv, router=None):
    out, err = io.StringIO(), io.StringIO()
    code = main(argv, router=router or FakeRouter(), out=out, err=err)
    return code, out.getvalue(), err.getvalue()


# ------------------------------------------------------------------ CLI
def test_brief_is_a_hitl_draft_with_findings_and_all_five_parts():
    code, out, _ = run(["investigate", "ACC-9042", "--case-id", "case-5"])
    assert code == 0
    assert out.startswith(BANNER) and "requires_compliance_hitl = True" in out
    assert "case-5" in out and "structuring (high): T001, T002, T003, T004" in out
    assert all(f"{part}:" in out for part in ("Who", "What", "When", "Where", "Why"))
    assert "no hits" in out and "AI-generated" in out


def test_json_output_is_schema_valid_and_hitl_flagged():
    code, out, _ = run(["investigate", "ACC-9042", "--json"])
    payload = json.loads(out)
    validate_sar(payload)
    assert code == 0 and payload["requires_compliance_hitl"] is True and payload["status"] == "pending_officer_approval"


@pytest.mark.parametrize("bad", ["9042", "acc-9042", "ACC-9042; rm -rf /", "ACC-$(whoami)", "ACC-", "ACC-9042 ACC-1177"])
def test_invalid_account_is_rejected_before_any_work(bad):
    router = FakeRouter()
    code, out, err = run(["investigate", bad], router)
    assert code == 2 and out == "" and "ACC-1234" in err
    assert router.calls == 0


def test_clean_account_exits_nonzero_without_a_model_call():
    router = FakeRouter()
    code, _, err = run(["investigate", "ACC-8821"], router)
    assert code == 1 and "no findings" in err and router.calls == 0


def test_provider_failure_is_reported_not_raised():
    code, _, err = run(["investigate", "ACC-9042"], FakeRouter(error=LLMRouterError("Both providers failed")))
    assert code == 1 and "Both providers failed" in err


def test_ungrounded_draft_is_reported_as_an_error():
    code, _, err = run(["investigate", "ACC-9042"], FakeRouter(NARRATIVE + " Also T999."))
    assert code == 1 and "not in the findings" in err


# ------------------------------------------------------------------ ledger mirror
def test_mirror_has_the_csv_schema_and_row_count(tmp_path):
    db = tmp_path / "ledger.db"
    written = build_ledger_db(db)
    with open(TXN_CSV, newline="", encoding="utf-8") as f:
        csv_rows = list(csv.DictReader(f))
    con = sqlite3.connect(db)
    try:
        assert [c[1] for c in con.execute("PRAGMA table_info(txns)")] == list(COLUMNS)
        assert con.execute("SELECT COUNT(*) FROM txns").fetchone()[0] == written == len(csv_rows)
        total = con.execute("SELECT ROUND(SUM(amount_usd), 2) FROM txns").fetchone()[0]
    finally:
        con.close()
    assert total == round(sum(float(r["amount_usd"]) for r in csv_rows), 2)


def test_mirror_contains_no_raw_card_numbers(tmp_path):
    db = tmp_path / "ledger.db"
    build_ledger_db(db)
    con = sqlite3.connect(db)
    try:
        cells = [str(v) for row in con.execute("SELECT * FROM txns") for v in row]
        masked = con.execute("SELECT COUNT(*) FROM txns WHERE memo LIKE '%[REDACTED:CARD]%'").fetchone()[0]
    finally:
        con.close()
    assert not [c for cell in cells for m in CARD_RE.finditer(cell) if luhn_ok((c := m.group(0)))]
    assert masked >= 1  # the seeded card-exposure memos are masked, not dropped


def test_rebuilding_replaces_the_previous_mirror(tmp_path):
    db = tmp_path / "ledger.db"
    build_ledger_db(db)
    build_ledger_db(db)
    con = sqlite3.connect(db)
    try:
        expected = sum(1 for _ in csv.DictReader(open(TXN_CSV, newline="", encoding="utf-8")))
        assert con.execute("SELECT COUNT(*) FROM txns").fetchone()[0] == expected
    finally:
        con.close()
