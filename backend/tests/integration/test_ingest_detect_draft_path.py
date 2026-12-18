"""MVP-1 integration: ingested ledger -> detection run -> findings the SAR reader serves.

The seed ledger is loaded through ingestion, detection reads it through its own port, and the
SAR ledger reader returns the stored ACC-9042 structuring finding citing real ledger txn_ids.
"""

# ruff: noqa: F811 (pytest fixtures are imported, then named as test arguments)
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.detection_wiring import DetectionFindingsSource, IngestedTransactionSource
from app.modules.audit.service import AuditWriter
from app.modules.detection.schemas.ports import DetectionTransaction
from app.modules.detection.service.facade import DetectionService
from app.modules.ingestion.models import Account, LedgerTransaction
from app.modules.ingestion.service import IngestionFacade
from app.modules.ingestion.service.seed import seed_from_csv
from tests.ingestion.conftest import make_facade
from tests.ingestion.ingestion_support import SEED_CSV
from tests.persistence.conftest import Seed, seed, session, sqlite_engine  # noqa: F401


class _Loaded:
    """Transactions read up front: the in-memory test engine shares one connection, so a second
    session opened while detection holds a transaction would roll that transaction back."""

    def __init__(self, rows: Sequence[DetectionTransaction]) -> None:
        self._rows = rows

    def load(self, tenant_id: uuid.UUID, batch_id: str | None) -> Sequence[DetectionTransaction]:
        return self._rows


class _AllAccounts:
    def visible_accounts(self, tenant_id: uuid.UUID, user_id: uuid.UUID) -> frozenset[uuid.UUID]:
        return frozenset()


def _load_and_detect(engine: Engine, seed_: Seed) -> IngestionFacade:
    facade = make_facade(engine)
    seed_from_csv(facade, tenant_id=seed_.tenant_id, actor_id=seed_.author_id, path=SEED_CSV)
    factory = lambda: Session(engine)  # noqa: E731
    rows = IngestedTransactionSource(factory).load(seed_.tenant_id, None)
    with Session(engine) as session:
        DetectionService(
            session,
            audit=AuditWriter(session),
            scope=_AllAccounts(),
            clock=lambda: datetime(2026, 12, 18, tzinfo=UTC),
        ).runner.run_batch(seed_.tenant_id, _Loaded(rows))
        session.commit()
    return facade


def test_the_seed_ledger_yields_the_acc_9042_structuring_finding(
    sqlite_engine: Engine, seed: Seed
) -> None:
    _load_and_detect(sqlite_engine, seed)
    factory = lambda: Session(sqlite_engine)  # noqa: E731
    with Session(sqlite_engine) as session:
        account_id = session.scalars(
            select(Account.id).where(
                Account.tenant_id == seed.tenant_id, Account.external_ref == "ACC-9042"
            )
        ).one()
        ledger_ids = set(
            session.scalars(
                select(LedgerTransaction.txn_id).where(
                    LedgerTransaction.tenant_id == seed.tenant_id
                )
            )
        )

    findings = DetectionFindingsSource(factory).findings_for(
        seed.tenant_id, uuid.uuid4(), account_id
    )

    structuring = [f for f in findings if f.typology == "structuring"]
    assert len(structuring) == 1
    assert structuring[0].txn_ids == ("T001", "T002", "T003", "T004")
    assert len(structuring[0].timestamps) == len(structuring[0].txn_ids)
    assert set(structuring[0].txn_ids) <= ledger_ids


def test_findings_are_scoped_to_the_tenant(sqlite_engine: Engine, seed: Seed) -> None:
    _load_and_detect(sqlite_engine, seed)
    factory = lambda: Session(sqlite_engine)  # noqa: E731
    with Session(sqlite_engine) as session:
        account_id = session.scalars(
            select(Account.id).where(Account.external_ref == "ACC-9042")
        ).one()

    assert (
        DetectionFindingsSource(factory).findings_for(uuid.uuid4(), uuid.uuid4(), account_id) == ()
    )
