"""``LedgerReader`` over ingested data: the port the sar module drafts from (FR-ING-05).

Reads the case's account's transactions from the ingestion tables. Identifiers were tokenized or
refused at the boundary, so what is returned is already masked. Findings come from detection
through ``FindingsSource``; until that module is wired the reader returns none, and the drafting
worker then stops with ``no_findings`` rather than invent any.

The case-to-account lookup is supplied by the composition root, because this module may not read
the cases tables.
"""

import uuid
from collections.abc import Callable
from decimal import Decimal
from typing import Protocol

from sqlalchemy.orm import Session

from app.modules.ingestion.repository import IngestionRepository
from app.modules.sar.schemas.ports import LedgerFinding, LedgerSnapshot, LedgerTransaction

MAX_TRANSACTIONS = 5000


class CaseAccountLookup(Protocol):
    def account_for_case(self, tenant_id: uuid.UUID, case_id: uuid.UUID) -> uuid.UUID | None:
        """The ingested account's ID for the case, or None when the case is not in the tenant."""


class FindingsSource(Protocol):
    def findings_for(
        self, tenant_id: uuid.UUID, case_id: uuid.UUID, account_id: uuid.UUID
    ) -> tuple[LedgerFinding, ...]:
        """Verified findings (detection) for the account, citing ledger txn_ids only."""


class NoFindings:
    def findings_for(
        self, tenant_id: uuid.UUID, case_id: uuid.UUID, account_id: uuid.UUID
    ) -> tuple[LedgerFinding, ...]:
        return ()


class IngestedLedgerReader:
    def __init__(
        self,
        session_factory: Callable[[], Session],
        cases: CaseAccountLookup,
        findings: FindingsSource | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._cases = cases
        self._findings = findings if findings is not None else NoFindings()

    def load(self, tenant_id: uuid.UUID, case_id: uuid.UUID) -> LedgerSnapshot:
        account_id = self._cases.account_for_case(tenant_id, case_id)
        if account_id is None:
            return LedgerSnapshot(transactions=(), findings=())
        with self._session_factory() as session:
            rows = IngestionRepository(session).transactions_for_account(
                tenant_id, account_id, MAX_TRANSACTIONS
            )
            transactions = tuple(
                LedgerTransaction(
                    txn_id=row.txn_id,
                    timestamp=row.occurred_text,
                    txn_type=row.txn_type,
                    amount=Decimal(row.amount_minor).scaleb(-2),
                    channel=row.channel,
                    counterparty=row.counterparty,
                    memo=row.memo,
                )
                for row in rows
            )
        return LedgerSnapshot(
            transactions=transactions,
            findings=self._findings.findings_for(tenant_id, case_id, account_id),
        )
