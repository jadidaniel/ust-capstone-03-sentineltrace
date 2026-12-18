"""Transactional outbox and relay (ADR-004, TECH_SPEC section 5).

A state change and the message that announces it commit in one database transaction: the
caller adds an ``OutboxRow`` to the same session as the state change. A relay then moves
unpublished rows to the broker. Delivery is at least once; handlers are idempotent on the job
ID, so a duplicate is harmless.

Ordering: only the oldest unpublished row of each aggregate (by ``seq``) is eligible in a
round, so a later row never overtakes an earlier one for the same aggregate, even when a
concurrent relay holds the earlier row (``FOR UPDATE SKIP LOCKED`` on PostgreSQL). If the
broker refuses a row, the aggregate waits; other aggregates continue.

Rows hold IDs and a small JSON payload only. ``last_error`` is an exception class name, never
a message, so a broker URL or credential cannot leak into the table.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    DateTime,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    select,
    text,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, aliased, mapped_column

from app.core.database import Base

log = logging.getLogger(__name__)

# BIGINT on PostgreSQL; SQLite only auto-increments an INTEGER primary key.
_SEQ_TYPE = BigInteger().with_variant(Integer(), "sqlite")


class OutboxRow(Base):
    """One message waiting for (or already given to) the broker."""

    __tablename__ = "queue_outbox"

    seq: Mapped[int] = mapped_column(_SEQ_TYPE, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    aggregate_type: Mapped[str] = mapped_column(String(32), nullable=False)
    aggregate_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    queue: Mapped[str] = mapped_column(String(32), nullable=False)
    task: Mapped[str] = mapped_column(String(96), nullable=False)
    payload: Mapped[str] = mapped_column(Text, nullable=False)
    dedupe_key: Mapped[str] = mapped_column(String(160), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("dedupe_key", name="uq_queue_outbox_dedupe_key"),
        Index("ix_queue_outbox_aggregate_type_aggregate_id", "aggregate_type", "aggregate_id"),
        # The relay scans only unpublished rows; a partial index keeps that scan small.
        Index(
            "ix_queue_outbox_pending",
            "seq",
            postgresql_where=text("published_at IS NULL"),
            sqlite_where=text("published_at IS NULL"),
        ),
    )


@dataclass(frozen=True)
class OutboxMessage:
    seq: int
    tenant_id: uuid.UUID
    aggregate_type: str
    aggregate_id: uuid.UUID
    queue: str
    task: str
    payload: Mapping[str, Any]


Publisher = Callable[[OutboxMessage], None]


def add_outbox(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    aggregate_type: str,
    aggregate_id: uuid.UUID,
    queue: str,
    task: str,
    payload: Mapping[str, Any],
    dedupe_key: str,
    now: datetime,
    redeliver: bool = False,
) -> OutboxRow:
    """Add a message in the caller's transaction. Never commits.

    A second call with the same ``dedupe_key`` finds the first row. With ``redeliver`` the row
    is marked unpublished again (the reaper uses this when a published message was lost).
    """
    existing = session.scalars(select(OutboxRow).where(OutboxRow.dedupe_key == dedupe_key)).first()
    if existing is not None:
        if redeliver:
            existing.published_at = None
        return existing
    row = OutboxRow(
        tenant_id=tenant_id,
        aggregate_type=aggregate_type,
        aggregate_id=aggregate_id,
        queue=queue,
        task=task,
        payload=json.dumps(dict(payload), sort_keys=True),
        dedupe_key=dedupe_key,
        attempts=0,
        created_at=now,
    )
    session.add(row)
    session.flush()
    return row


def add_outbox_committed(
    session_factory: Callable[[], Session],
    *,
    redeliver: bool = False,
    **kwargs: Any,  # noqa: ANN401
) -> None:
    """``add_outbox`` in its own short transaction. A lost insert race is not an error."""
    with session_factory() as session:
        try:
            add_outbox(session, redeliver=redeliver, **kwargs)
            session.commit()
        except IntegrityError:
            session.rollback()  # another writer added the same dedupe key first


class OutboxRelay:
    """Moves unpublished rows to the broker, oldest first, one row per aggregate per round."""

    def __init__(
        self,
        session_factory: Callable[[], Session],
        publish: Publisher,
        *,
        batch_size: int = 100,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._session_factory = session_factory
        self._publish = publish
        self._batch_size = batch_size
        self._clock = clock

    def relay_once(self) -> int:
        """One round. Returns how many rows were published."""
        earlier = aliased(OutboxRow)
        head = ~(
            select(earlier.seq)
            .where(
                earlier.aggregate_type == OutboxRow.aggregate_type,
                earlier.aggregate_id == OutboxRow.aggregate_id,
                earlier.published_at.is_(None),
                earlier.seq < OutboxRow.seq,
            )
            .exists()
        )
        sent = 0
        with self._session_factory() as session:
            rows = session.scalars(
                select(OutboxRow)
                .where(OutboxRow.published_at.is_(None), head)
                .order_by(OutboxRow.seq)
                .limit(self._batch_size)
                .with_for_update(skip_locked=True)
            ).all()
            for row in rows:
                message = OutboxMessage(
                    seq=row.seq,
                    tenant_id=row.tenant_id,
                    aggregate_type=row.aggregate_type,
                    aggregate_id=row.aggregate_id,
                    queue=row.queue,
                    task=row.task,
                    payload=json.loads(row.payload),
                )
                try:
                    self._publish(message)
                except Exception as exc:
                    row.attempts += 1
                    row.last_error = type(exc).__name__[:64]
                    log.warning("outbox publish failed: %s", row.last_error)
                    continue
                row.published_at = self._clock()
                row.last_error = None
                sent += 1
            session.commit()
        return sent
