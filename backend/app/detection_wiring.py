"""Adapters that connect ingestion, detection and SAR drafting (MVP-1 integration).

Detection reads transactions through its own ``TransactionSource`` port, and SAR drafting reads
verified findings through ingestion's ``FindingsSource`` port. Neither module imports the other,
so the two adapters live here with the composition root, which may see every module.

Known gap: ingestion masks card-shaped text in a memo before it is stored (S1.1), so detection's
card-exposure typology sees the mask, not a card number, when it reads ingested data.
"""

import uuid
from collections.abc import Callable, Sequence
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.detection.models import Finding
from app.modules.detection.schemas.ports import DetectionTransaction
from app.modules.ingestion.models import Account, LedgerTransaction
from app.modules.sar.schemas.ports import LedgerFinding

_MINOR_UNITS = Decimal(100)


class IngestedTransactionSource:
    """Detection's ``TransactionSource`` over the ingested ledger (tenant-scoped)."""

    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self._session_factory = session_factory

    def load(self, tenant_id: uuid.UUID, batch_id: str | None) -> Sequence[DetectionTransaction]:
        query = (
            select(LedgerTransaction, Account.external_ref)
            .join(
                Account,
                (Account.id == LedgerTransaction.account_id)
                & (Account.tenant_id == LedgerTransaction.tenant_id),
            )
            .where(LedgerTransaction.tenant_id == tenant_id)
            .order_by(LedgerTransaction.occurred_at, LedgerTransaction.txn_id)
        )
        if batch_id is not None:
            query = query.where(LedgerTransaction.batch_id == uuid.UUID(batch_id))
        with self._session_factory() as session:
            return tuple(
                DetectionTransaction(
                    txn_id=row.txn_id,
                    account_id=row.account_id,
                    account_ref=ref,
                    timestamp=row.occurred_text,
                    txn_type=row.txn_type,
                    amount=Decimal(row.amount_minor) / _MINOR_UNITS,
                    channel=row.channel,
                    memo=row.memo,
                )
                for row, ref in session.execute(query).all()
            )


class DetectionFindingsSource:
    """Ingestion's ``FindingsSource`` over stored detection findings (tenant-scoped)."""

    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self._session_factory = session_factory

    def findings_for(
        self, tenant_id: uuid.UUID, case_id: uuid.UUID, account_id: uuid.UUID
    ) -> tuple[LedgerFinding, ...]:
        with self._session_factory() as session:
            rows = session.scalars(
                select(Finding)
                .where(Finding.tenant_id == tenant_id, Finding.account_id == account_id)
                .order_by(Finding.first_ts, Finding.typology)
            ).all()
            return tuple(
                LedgerFinding(
                    typology=row.typology,
                    severity=row.severity,
                    txn_ids=tuple(row.txn_ids),
                    timestamps=tuple(row.timestamps),
                    summary=row.summary,
                )
                for row in rows
            )
