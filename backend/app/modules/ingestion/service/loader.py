"""Load validated rows, quarantine the rest and record lineage (FR-ING-04, FR-ING-05).

The loader never commits; the caller owns the transaction. Nothing it writes or returns carries
a rejected value: quarantine rows hold the row number, the field and the rule code only.
"""

import uuid
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy.orm import Session

from app.modules.ingestion.models import (
    Account,
    IngestionBatch,
    LedgerTransaction,
    QuarantineRow,
)
from app.modules.ingestion.repository import IngestionRepository
from app.modules.ingestion.schemas import contract as c
from app.modules.ingestion.service.identifiers import AccountTokenizer
from app.modules.ingestion.service.validation import ValidRecord, Violation, validate_row


@dataclass
class LoadResult:
    rows_total: int = 0
    rows_loaded: int = 0
    rows_duplicate: int = 0
    quarantined_rows: int = 0
    by_rule: Counter[str] = field(default_factory=Counter)
    by_field: Counter[str] = field(default_factory=Counter)
    masked_by_field: Counter[str] = field(default_factory=Counter)


def load_rows(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    batch: IngestionBatch,
    header: Sequence[str],
    rows: Sequence[Sequence[str]],
    tokenizer: AccountTokenizer | None,
    now: datetime,
    new_id: Callable[[], uuid.UUID] = uuid.uuid4,
) -> LoadResult:
    """Validate every row, load the valid ones, quarantine the others. ``batch`` is persisted."""
    repo = IngestionRepository(session)
    result = LoadResult(rows_total=len(rows))
    parsed: list[tuple[int, ValidRecord]] = []
    quarantine: list[tuple[int, list[Violation]]] = []

    for number, cells in enumerate(rows, start=1):
        if len(cells) != len(header):
            quarantine.append((number, [Violation("row", c.ROW_WRONG_COLUMN_COUNT)]))
            continue
        outcome = validate_row(dict(zip(header, cells, strict=True)), tokenizer)
        if isinstance(outcome, list):
            quarantine.append((number, outcome))
        else:
            parsed.append((number, outcome))

    known = repo.existing_hashes(tenant_id, [record.txn_id for _, record in parsed])
    seen: dict[str, str] = {}
    accounts: dict[str, uuid.UUID] = {}
    to_insert: list[LedgerTransaction] = []
    for number, record in parsed:
        prior = known.get(record.txn_id) or seen.get(record.txn_id)
        if prior is not None:
            if prior == record.row_hash:
                result.rows_duplicate += 1
            else:
                quarantine.append((number, [Violation("txn_id", c.ROW_CONFLICTING_DUPLICATE)]))
            continue
        seen[record.txn_id] = record.row_hash
        result.masked_by_field.update(record.masked_fields)
        account_id = accounts.get(record.account_ref)
        if account_id is None:
            account_id = _account_id(repo, tenant_id, record, now, new_id)
            accounts[record.account_ref] = account_id
        to_insert.append(
            LedgerTransaction(
                id=new_id(),
                tenant_id=tenant_id,
                batch_id=batch.id,
                account_id=account_id,
                txn_id=record.txn_id,
                occurred_at=record.occurred_at,
                occurred_text=record.occurred_text,
                txn_type=record.txn_type,
                amount_minor=record.amount_minor,
                currency=c.CURRENCY,
                channel=record.channel,
                counterparty=record.counterparty,
                memo=record.memo,
                row_hash=record.row_hash,
                source=batch.source,
                schema_version=batch.schema_version,
                loaded_at=now,
            )
        )
    repo.add_transactions(to_insert)
    result.rows_loaded = len(to_insert)

    quarantine.sort(key=lambda item: item[0])
    kept: list[QuarantineRow] = []
    for number, violations in quarantine:
        result.quarantined_rows += 1
        for rule in {v.rule for v in violations}:
            result.by_rule[rule] += 1
        for name in {v.field for v in violations}:
            result.by_field[name] += 1
        if len(kept) < c.MAX_QUARANTINE_ROWS_KEPT:
            kept.extend(
                QuarantineRow(
                    id=new_id(),
                    tenant_id=tenant_id,
                    batch_id=batch.id,
                    row_number=number,
                    field=v.field,
                    rule=v.rule,
                    created_at=now,
                )
                for v in violations
            )
    repo.add_quarantine(kept)
    return result


def _account_id(
    repo: IngestionRepository,
    tenant_id: uuid.UUID,
    record: ValidRecord,
    now: datetime,
    new_id: Callable[[], uuid.UUID],
) -> uuid.UUID:
    existing = repo.get_account(tenant_id, record.account_ref)
    if existing is not None:
        return existing.id
    account = Account(
        id=new_id(),
        tenant_id=tenant_id,
        external_ref=record.account_ref,
        ref_kind=record.ref_kind,
        created_at=now,
    )
    repo.add_account(account)
    return account.id
