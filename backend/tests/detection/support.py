"""Fakes and builders for the detection tests. Synthetic data only."""

from __future__ import annotations

import csv
import uuid
from collections.abc import Iterable, Sequence
from decimal import Decimal
from pathlib import Path

from app.modules.detection.schemas.ports import DetectionTransaction

DATA_DIR = Path(__file__).parent / "data"
LEDGER_CSV = DATA_DIR / "aml_transactions.csv"
_NAMESPACE = uuid.UUID("00000000-0000-0000-0000-00000000d3c7")


def account_uuid(ref: str) -> uuid.UUID:
    return uuid.uuid5(_NAMESPACE, ref)


def txn(
    txn_id: str,
    day: str,
    account_ref: str = "ACC-9042",
    txn_type: str = "DEPOSIT",
    amount: str = "9800.00",
    channel: str = "BRANCH",
    memo: str = "",
) -> DetectionTransaction:
    return DetectionTransaction(
        txn_id=txn_id,
        account_id=account_uuid(account_ref),
        account_ref=account_ref,
        timestamp=day,
        txn_type=txn_type,
        amount=Decimal(amount),
        channel=channel,
        memo=memo,
    )


def load_ledger_csv(path: Path = LEDGER_CSV) -> list[DetectionTransaction]:
    with path.open(newline="", encoding="utf-8") as handle:
        return [
            txn(
                row["txn_id"],
                row["date"],
                row["account_id"],
                row["txn_type"],
                row["amount_usd"],
                row["channel"],
                row["memo"],
            )
            for row in csv.DictReader(handle)
        ]


class FakeSource:
    """A ``TransactionSource`` over a list. ``batches`` maps a batch ID to its rows."""

    def __init__(
        self,
        transactions: Iterable[DetectionTransaction],
        batches: dict[str, Sequence[DetectionTransaction]] | None = None,
    ) -> None:
        self.transactions = list(transactions)
        self.batches = batches or {}
        self.calls: list[tuple[uuid.UUID, str | None]] = []

    def load(self, tenant_id: uuid.UUID, batch_id: str | None) -> Sequence[DetectionTransaction]:
        self.calls.append((tenant_id, batch_id))
        if batch_id is not None and batch_id in self.batches:
            return self.batches[batch_id]
        return self.transactions


class FakeScope:
    """An ``AccountScope`` with a fixed assignment table."""

    def __init__(self) -> None:
        self.assigned: dict[uuid.UUID, set[uuid.UUID]] = {}

    def assign(self, user_id: uuid.UUID, *account_refs: str) -> None:
        self.assigned.setdefault(user_id, set()).update(account_uuid(r) for r in account_refs)

    def visible_accounts(self, tenant_id: uuid.UUID, user_id: uuid.UUID) -> frozenset[uuid.UUID]:
        return frozenset(self.assigned.get(user_id, set()))
