"""``IngestedLedgerReader``: the sar module's ledger port over ingested data."""

# ruff: noqa: F811
import uuid
from decimal import Decimal

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.composition import DbCaseAccountLookup
from app.modules.cases.models import Alert, Case
from app.modules.ingestion.models import Account
from app.modules.ingestion.service import IngestedLedgerReader, IngestionFacade
from app.modules.ingestion.service.seed import seed_from_csv
from app.modules.sar.schemas.ports import LedgerFinding, LedgerReader
from tests.ingestion.ingestion_support import SEED_CSV
from tests.persistence.conftest import Seed, _utc, seed, session, sqlite_engine  # noqa: F401


def _case_for(engine: Engine, seed_: Seed, external_ref: str) -> uuid.UUID:
    with Session(engine) as db:
        account_id = db.scalars(
            select(Account.id).where(Account.external_ref == external_ref)
        ).one()
        alert = Alert(
            id=uuid.uuid4(),
            tenant_id=seed_.tenant_id,
            account_id=account_id,
            rule_version_id=uuid.uuid4(),
            observed_at=_utc(2026, 12, 1),
        )
        db.add(alert)
        db.flush()
        case = Case(
            id=uuid.uuid4(),
            tenant_id=seed_.tenant_id,
            alert_id=alert.id,
            account_id=account_id,
            state="Drafting",
            version=1,
        )
        db.add(case)
        db.commit()
        return case.id


class _Findings:
    def findings_for(
        self, tenant_id: uuid.UUID, case_id: uuid.UUID, account_id: uuid.UUID
    ) -> tuple[LedgerFinding, ...]:
        return (LedgerFinding("structuring", "high", ("T001",), ("2026-11-02",), "four deposits"),)


def test_reader_returns_the_cases_account_transactions(
    facade: IngestionFacade, sqlite_engine: Engine, seed: Seed
) -> None:
    seed_from_csv(facade, tenant_id=seed.tenant_id, actor_id=seed.author_id, path=SEED_CSV)
    case_id = _case_for(sqlite_engine, seed, "ACC-9042")
    reader: LedgerReader = IngestedLedgerReader(
        lambda: Session(sqlite_engine),
        DbCaseAccountLookup(lambda: Session(sqlite_engine)),
        _Findings(),
    )

    snapshot = reader.load(seed.tenant_id, case_id)

    assert len(snapshot.transactions) == 10
    first = snapshot.transactions[0]
    assert (first.txn_id, first.timestamp, first.amount) == (
        "T001",
        "2026-11-02",
        Decimal("9800.00"),
    )
    assert first.txn_type == "DEPOSIT"
    assert first.channel == "BRANCH"
    stamps = [t.timestamp for t in snapshot.transactions]
    assert stamps == sorted(stamps)
    assert snapshot.findings[0].typology == "structuring"


def test_reader_has_no_findings_by_default_and_is_tenant_scoped(
    facade: IngestionFacade, sqlite_engine: Engine, seed: Seed
) -> None:
    seed_from_csv(facade, tenant_id=seed.tenant_id, actor_id=seed.author_id, path=SEED_CSV)
    case_id = _case_for(sqlite_engine, seed, "ACC-9042")
    reader = IngestedLedgerReader(
        lambda: Session(sqlite_engine), DbCaseAccountLookup(lambda: Session(sqlite_engine))
    )

    assert reader.load(seed.tenant_id, case_id).findings == ()
    other = reader.load(seed.other_tenant_id, case_id)
    assert other.transactions == ()
    assert other.findings == ()
    assert reader.load(seed.tenant_id, uuid.uuid4()).transactions == ()
