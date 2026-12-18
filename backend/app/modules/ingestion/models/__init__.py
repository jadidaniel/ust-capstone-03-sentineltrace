"""ORM models of the ingestion module (TECH_SPEC section 4; FR-ING-01 to FR-ING-05).

No column holds a raw card, IBAN or other identity-document number. An account identifier is
either a ledger reference (``ACC-<digits>``, synthetic) or an HMAC token. Quarantine rows keep
the row number, the field name and the rule code, never the value.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, in_check

BATCH_STATUSES: tuple[str, ...] = ("completed", "completed_with_quarantine", "rejected")
SOURCE_KINDS: tuple[str, ...] = ("csv", "parquet", "rest")
REF_KINDS: tuple[str, ...] = ("ledger", "token")


class Account(Base):
    """An account the ledger refers to. ``id`` is the key other modules use (alerts, cases)."""

    __tablename__ = "account"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenant.id"), nullable=False)
    external_ref: Mapped[str] = mapped_column(String(64), nullable=False)
    ref_kind: Mapped[str] = mapped_column(String(10), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_account_tenant_id_id"),
        UniqueConstraint("tenant_id", "external_ref", name="uq_account_tenant_id_external_ref"),
        CheckConstraint(in_check("ref_kind", REF_KINDS), name="ck_account_ref_kind"),
    )


class IngestionBatch(Base):
    __tablename__ = "ingestion_batch"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenant.id"), nullable=False)
    source: Mapped[str] = mapped_column(String(64), nullable=False)
    source_kind: Mapped[str] = mapped_column(String(10), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    rows_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows_loaded: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows_duplicate: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows_quarantined: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Counts per rule code, and the field names and rules of a rejected file. No values.
    report: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_ingestion_batch_tenant_id_id"),
        CheckConstraint(in_check("status", BATCH_STATUSES), name="ck_ingestion_batch_status"),
        CheckConstraint(
            in_check("source_kind", SOURCE_KINDS), name="ck_ingestion_batch_source_kind"
        ),
        Index("ix_ingestion_batch_tenant_id_created_at", "tenant_id", "created_at"),
    )


class LedgerTransaction(Base):
    """One loaded transaction with its lineage (batch, source, load time, schema version)."""

    __tablename__ = "ledger_transaction"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenant.id"), nullable=False)
    batch_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    account_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    txn_id: Mapped[str] = mapped_column(String(64), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    occurred_text: Mapped[str] = mapped_column(String(40), nullable=False)
    txn_type: Mapped[str] = mapped_column(String(20), nullable=False)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="USD")
    channel: Mapped[str] = mapped_column(String(20), nullable=False)
    counterparty: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    memo: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    row_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    source: Mapped[str] = mapped_column(String(64), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(16), nullable=False)
    loaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("tenant_id", "txn_id", name="uq_ledger_transaction_tenant_id_txn_id"),
        CheckConstraint("amount_minor > 0", name="ck_ledger_transaction_amount_positive"),
        ForeignKeyConstraint(
            ["tenant_id", "batch_id"],
            ["ingestion_batch.tenant_id", "ingestion_batch.id"],
            name="fk_ledger_transaction_batch",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "account_id"],
            ["account.tenant_id", "account.id"],
            name="fk_ledger_transaction_account",
        ),
        Index(
            "ix_ledger_transaction_tenant_id_account_id_occurred_at",
            "tenant_id",
            "account_id",
            "occurred_at",
        ),
        Index("ix_ledger_transaction_tenant_id_batch_id", "tenant_id", "batch_id"),
    )


class QuarantineRow(Base):
    """A refused row: where it was and which rule it broke. The value is never kept."""

    __tablename__ = "ingestion_quarantine"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenant.id"), nullable=False)
    batch_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    row_number: Mapped[int] = mapped_column(Integer, nullable=False)
    field: Mapped[str] = mapped_column(String(64), nullable=False)
    rule: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "batch_id"],
            ["ingestion_batch.tenant_id", "ingestion_batch.id"],
            name="fk_ingestion_quarantine_batch",
        ),
        Index("ix_ingestion_quarantine_tenant_id_batch_id", "tenant_id", "batch_id"),
    )


class IdempotencyKey(Base):
    """REST idempotency (TECH_SPEC section 3): same key and body replays the first response."""

    __tablename__ = "ingestion_idempotency"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenant.id"), nullable=False)
    key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    status_code: Mapped[int] = mapped_column(Integer, nullable=False)
    response: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("tenant_id", "key", name="uq_ingestion_idempotency_tenant_id_key"),
    )
