"""Synthetic ID-shaped values for the ingestion tests, built with the gateway's own checksums.

Nothing here is a real card, IBAN or ID number: each value is found by search so that it passes
the checksum, then used only to prove it is refused or tokenized.
"""

import csv
import io
from pathlib import Path

from app.modules.ai_gateway.guardrails.middleware import aadhaar_ok, iban_ok, luhn_ok

REPO_ROOT = Path(__file__).resolve().parents[3]
SEED_CSV = REPO_ROOT / "data" / "aml_transactions.csv"
HEADER = [
    "txn_id",
    "date",
    "account_id",
    "counterparty",
    "txn_type",
    "amount_usd",
    "channel",
    "memo",
]


def synthetic_card() -> str:
    body = "401288" + "000000" + "123"
    for check in range(10):
        if luhn_ok(body + str(check)):
            return body + str(check)
    raise AssertionError


def synthetic_aadhaar() -> str:
    body = "23456789012"
    for check in range(10):
        if aadhaar_ok(body + str(check)):
            return body + str(check)
    raise AssertionError


def synthetic_iban() -> str:
    for check in range(10, 100):
        candidate = f"DE{check}370400440532013000"
        if iban_ok(candidate):
            return candidate
    raise AssertionError


def synthetic_ssn() -> str:
    return "900-12-3456"


def row(**overrides: str) -> dict[str, str]:
    base = {
        "txn_id": "X001",
        "date": "2026-11-02",
        "account_id": "ACC-9042",
        "counterparty": "Cash deposit",
        "txn_type": "DEPOSIT",
        "amount_usd": "9800.00",
        "channel": "BRANCH",
        "memo": "Cash deposit",
    }
    base.update(overrides)
    return base


def csv_bytes(rows: list[dict[str, str]], header: list[str] | None = None) -> bytes:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    columns = header if header is not None else HEADER
    writer.writerow(columns)
    for item in rows:
        writer.writerow([item.get(name, "") for name in columns])
    return out.getvalue().encode("utf-8")
