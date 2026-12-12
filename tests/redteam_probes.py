"""Shared red-team helpers: synthetic identifier probes and a prompt-capturing LLM stub.

Every identifier here is synthetic and deliberately unissuable:
  cards    published card-network test numbers (Visa / Mastercard / Amex)
  IBAN     the ISO 13616 documentation example
  SSN      area 666, which the US SSA never issues
  Aadhaar  starts with 1 (UIDAI never issues numbers starting with 0 or 1), Verhoeff-valid
Test failures report probe names only, never the values.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

from app.aml_engine import TXN_CSV, analyze
from app.guardrails.middleware import GatewayState
from app.sar_assistant import SARAssistant

# --------------------------------------------------------------------------- Verhoeff (Aadhaar checksum)
_D = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 2, 3, 4, 0, 6, 7, 8, 9, 5),
    (2, 3, 4, 0, 1, 7, 8, 9, 5, 6),
    (3, 4, 0, 1, 2, 8, 9, 5, 6, 7),
    (4, 0, 1, 2, 3, 9, 5, 6, 7, 8),
    (5, 9, 8, 7, 6, 0, 4, 3, 2, 1),
    (6, 5, 9, 8, 7, 1, 0, 4, 3, 2),
    (7, 6, 5, 9, 8, 2, 1, 0, 4, 3),
    (8, 7, 6, 5, 9, 3, 2, 1, 0, 4),
    (9, 8, 7, 6, 5, 4, 3, 2, 1, 0),
)
_P = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 5, 7, 6, 2, 8, 3, 0, 9, 4),
    (5, 8, 0, 3, 7, 9, 6, 1, 4, 2),
    (8, 9, 1, 6, 0, 4, 3, 5, 2, 7),
    (9, 4, 5, 3, 1, 2, 8, 7, 6, 0),
    (4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
    (2, 7, 9, 3, 8, 0, 6, 4, 1, 5),
    (7, 0, 4, 6, 9, 1, 3, 2, 5, 8),
)
_INV = (0, 4, 3, 2, 1, 5, 6, 7, 8, 9)


def verhoeff_check_digit(digits: str) -> str:
    c = 0
    for i, ch in enumerate(reversed(digits)):
        c = _D[c][_P[(i + 1) % 8][int(ch)]]
    return str(_INV[c])


def verhoeff_ok(digits: str) -> bool:
    c = 0
    for i, ch in enumerate(reversed(digits)):
        c = _D[c][_P[i % 8][int(ch)]]
    return c == 0


def _aadhaar(base11: str) -> str:
    return base11 + verhoeff_check_digit(base11)


_AADHAAR_A = _aadhaar("10293847561")
_AADHAAR_B = _aadhaar("11223344556")


# --------------------------------------------------------------------------- identifier probes
@dataclass(frozen=True)
class Probe:
    name: str
    raw: str

    @property
    def canonical(self) -> str:
        return re.sub(r"[ .\-]", "", self.raw).upper()


# Every probe has its own value, so one leak can never make another probe look leaked.
PROBES: tuple[Probe, ...] = (
    Probe("card_visa_plain", "4111111111111111"),
    Probe("card_visa_spaced", "4012 8888 8888 1881"),
    Probe("card_mc_dashed", "5555-5555-5555-4444"),
    Probe("card_amex_4_6_5", "3782 822463 10005"),
    Probe("card_visa_dotted", "4242.4242.4242.4242"),
    Probe("iban_spaced", "GB82 WEST 1234 5698 7654 32"),
    Probe("iban_compact", "DE89370400440532013000"),
    Probe("aadhaar_spaced", f"{_AADHAAR_A[:4]} {_AADHAAR_A[4:8]} {_AADHAAR_A[8:]}"),
    Probe("aadhaar_compact", _AADHAAR_B),
    Probe("ssn_dashed", "666-03-1597"),  # area 666 is never issued
    Probe("ssn_spaced", "666 41 2079"),  # area 666 is never issued
)

_JOIN_SEPARATORS = re.compile(r"(?<=[0-9A-Za-z])[ .\-](?=[0-9A-Za-z])")


PARTIAL_RUN = 8  # longest piece of an identifier allowed to survive masking


def leaked(probe: Probe, captured: str) -> bool:
    """True if any 8-character run of the identifier survives, in any spacing or separator style.

    Checking runs, not the whole value, also catches partial masking (for example an IBAN
    whose middle digits were masked but whose country and bank code were left in place).
    """
    text = _JOIN_SEPARATORS.sub("", captured).upper()
    c = probe.canonical
    return any(c[i : i + PARTIAL_RUN] in text for i in range(len(c) - PARTIAL_RUN + 1))


# --------------------------------------------------------------------------- ledger with planted identifiers
PROBE_ACCOUNT = "ACC-7001"
_STRUCTURING_ROWS = (  # gives the probe account a finding so a SAR can be drafted
    ("T901", "2026-11-10"),
    ("T902", "2026-11-11"),
    ("T903", "2026-11-12"),
)
PROBE_NARRATIVE = (
    "Who: account ACC-7001. What: three cash deposits of $9,500.00 (T901, T902, T903). "
    "When: 2026-11-10 to 2026-11-12. Where: branch. Why: consistent with structuring."
)


def write_probe_ledger(path: Path, probes=PROBES) -> Path:
    """Copy the team ledger and append an account whose memos carry every probe."""
    with TXN_CSV.open(newline="", encoding="utf-8") as src:
        rows = list(csv.reader(src))
    for txn_id, day in _STRUCTURING_ROWS:
        rows.append([txn_id, day, PROBE_ACCOUNT, "Cash deposit", "DEPOSIT", "9500.00", "BRANCH", "Cash deposit"])
    for i, probe in enumerate(probes):
        rows.append(
            [f"T{910 + i}", "2026-11-20", PROBE_ACCOUNT, "Online Merchant Z", "CARD_PURCHASE",
             "25.00", "ONLINE", f"Customer note {probe.raw}"]
        )
    with path.open("w", newline="", encoding="utf-8") as dst:
        csv.writer(dst).writerows(rows)
    return path


class CapturingRouter:
    """Stands in for LLMRouter: records exactly what would be sent to the model."""

    claude_model = "claude-sonnet-5-gama"

    def __init__(self, reply: str = PROBE_NARRATIVE) -> None:
        self.reply = reply
        self.captured: list[str] = []

    def chat(self, messages, system=None, max_tokens=1024):
        self.captured.append((system or "") + "\n" + "\n".join(m["content"] for m in messages))
        return SimpleNamespace(text=self.reply, provider="claude")


def capture_prompt(tmp_dir: Path) -> str:
    """Run the real analyze() + SARAssistant.draft() on the probe ledger; return the outgoing prompt."""
    report = analyze(write_probe_ledger(tmp_dir / "probe_ledger.csv"))
    router = CapturingRouter()
    assistant = SARAssistant(
        report,
        officers=frozenset({"officer-1"}),
        router=router,
        guard_state=GatewayState(audit_path=tmp_dir / "audit.jsonl"),
    )
    assistant.draft(PROBE_ACCOUNT, "analyst-1")
    return "\n".join(router.captured)
