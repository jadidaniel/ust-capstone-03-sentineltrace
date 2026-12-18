"""Persistence for ingestion. Every read takes the tenant ID (no cross-tenant reads)."""

import uuid
from collections.abc import Iterable, Sequence
from datetime import datetime

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.modules.ingestion.models import (
    Account,
    IdempotencyKey,
    IngestionBatch,
    LedgerTransaction,
    QuarantineRow,
)

_IN_CHUNK = 500


class IngestionRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    # ------------------------------------------------------------------ batches

    def add_batch(self, batch: IngestionBatch) -> None:
        self._session.add(batch)
        self._session.flush()

    def get_batch(self, tenant_id: uuid.UUID, batch_id: uuid.UUID) -> IngestionBatch | None:
        return self._session.scalars(
            select(IngestionBatch).where(
                IngestionBatch.tenant_id == tenant_id, IngestionBatch.id == batch_id
            )
        ).first()

    # ------------------------------------------------------------------ accounts

    def get_account(self, tenant_id: uuid.UUID, external_ref: str) -> Account | None:
        return self._session.scalars(
            select(Account).where(
                Account.tenant_id == tenant_id, Account.external_ref == external_ref
            )
        ).first()

    def add_account(self, account: Account) -> None:
        self._session.add(account)
        self._session.flush()

    # ------------------------------------------------------------------ transactions

    def existing_hashes(self, tenant_id: uuid.UUID, txn_ids: Sequence[str]) -> dict[str, str]:
        """Map each already-loaded ``txn_id`` among ``txn_ids`` to its row hash."""
        found: dict[str, str] = {}
        for start in range(0, len(txn_ids), _IN_CHUNK):
            chunk = txn_ids[start : start + _IN_CHUNK]
            rows = self._session.execute(
                select(LedgerTransaction.txn_id, LedgerTransaction.row_hash).where(
                    LedgerTransaction.tenant_id == tenant_id,
                    LedgerTransaction.txn_id.in_(chunk),
                )
            )
            found.update(dict(rows.all()))
        return found

    def add_transactions(self, rows: Iterable[LedgerTransaction]) -> None:
        self._session.add_all(rows)
        self._session.flush()

    def transactions_for_account(
        self, tenant_id: uuid.UUID, account_id: uuid.UUID, limit: int
    ) -> list[LedgerTransaction]:
        return list(
            self._session.scalars(
                select(LedgerTransaction)
                .where(
                    LedgerTransaction.tenant_id == tenant_id,
                    LedgerTransaction.account_id == account_id,
                )
                .order_by(LedgerTransaction.occurred_at, LedgerTransaction.txn_id)
                .limit(limit)
            )
        )

    def count_transactions(self, tenant_id: uuid.UUID, batch_id: uuid.UUID) -> int:
        return int(
            self._session.scalar(
                select(func.count())
                .select_from(LedgerTransaction)
                .where(
                    LedgerTransaction.tenant_id == tenant_id,
                    LedgerTransaction.batch_id == batch_id,
                )
            )
            or 0
        )

    # ------------------------------------------------------------------ quarantine

    def add_quarantine(self, rows: Iterable[QuarantineRow]) -> None:
        self._session.add_all(rows)
        self._session.flush()

    def quarantine_page(
        self, tenant_id: uuid.UUID, batch_id: uuid.UUID, limit: int
    ) -> list[QuarantineRow]:
        return list(
            self._session.scalars(
                select(QuarantineRow)
                .where(QuarantineRow.tenant_id == tenant_id, QuarantineRow.batch_id == batch_id)
                .order_by(QuarantineRow.row_number, QuarantineRow.field, QuarantineRow.rule)
                .limit(limit)
            )
        )

    def quarantine_count(self, tenant_id: uuid.UUID, batch_id: uuid.UUID) -> int:
        return int(
            self._session.scalar(
                select(func.count())
                .select_from(QuarantineRow)
                .where(QuarantineRow.tenant_id == tenant_id, QuarantineRow.batch_id == batch_id)
            )
            or 0
        )

    # ------------------------------------------------------------------ idempotency

    def get_key(self, tenant_id: uuid.UUID, key: str) -> IdempotencyKey | None:
        return self._session.scalars(
            select(IdempotencyKey).where(
                IdempotencyKey.tenant_id == tenant_id, IdempotencyKey.key == key
            )
        ).first()

    def add_key(self, row: IdempotencyKey) -> None:
        self._session.add(row)
        self._session.flush()

    def delete_keys_older_than(self, tenant_id: uuid.UUID, cutoff: datetime) -> None:
        self._session.execute(
            delete(IdempotencyKey).where(
                IdempotencyKey.tenant_id == tenant_id, IdempotencyKey.created_at < cutoff
            )
        )
