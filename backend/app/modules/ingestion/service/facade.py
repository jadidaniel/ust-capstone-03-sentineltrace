"""Unit-of-work wrapper that implements ``IngestionPort`` for the api layer.

Each call opens a session, runs one action and commits. If the action or its audit write raises,
the session is rolled back, so nothing is committed without its audit event (FR-AUD-04). The api
package never imports this file; the composition root builds it.

Roles are checked first and default to denied. Reports and errors carry field names, row numbers
and rule codes, never a value.
"""

import hashlib
import json
import uuid
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, TypeVar

from sqlalchemy.orm import Session

from app.modules.audit.schemas import AuditEventType, AuditRecorder
from app.modules.ingestion.models import IdempotencyKey, IngestionBatch
from app.modules.ingestion.repository import IngestionRepository
from app.modules.ingestion.schemas import (
    PERMISSIONS,
    SCHEMA_VERSION,
    BatchNotFoundError,
    BatchOut,
    EventOut,
    IdempotencyConflictError,
    PermissionDeniedError,
    Principal,
    QuarantineItem,
    QuarantineReport,
    TransactionEvent,
)
from app.modules.ingestion.schemas import contract as c
from app.modules.ingestion.service.identifiers import AccountTokenizer
from app.modules.ingestion.service.loader import LoadResult, load_rows
from app.modules.ingestion.service.parsing import FileError, FileRejectedError, parse
from app.modules.ingestion.service.validation import ValidRecord, Violation, validate_row

T = TypeVar("T")
IDEMPOTENCY_TTL = timedelta(hours=24)
REST_SOURCE = "rest"
_MAX_SOURCE = 64


def safe_source_label(source: str) -> str:
    """A source label names a system or file. Keep it to a safe shape; never an ID-shaped value."""
    cleaned = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in source.strip())
    cleaned = cleaned[:_MAX_SOURCE] or "upload"
    # Letters, digits and ``._-`` only; a long digit run could still be an ID, so mask it.
    out, run = [], 0
    for ch in cleaned:
        run = run + 1 if ch.isdigit() else 0
        out.append("x" if run >= 9 else ch)
    return "".join(out)


class IngestionFacade:
    def __init__(
        self,
        *,
        session_factory: Callable[[], Session],
        audit_factory: Callable[[Session], AuditRecorder],
        tokenizer: AccountTokenizer | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._session_factory = session_factory
        self._audit_factory = audit_factory
        self._tokenizer = tokenizer
        self._clock = clock

    def _run(self, work: Callable[[Session, AuditRecorder], T]) -> T:
        session = self._session_factory()
        try:
            result = work(session, self._audit_factory(session))
            session.commit()
            return result
        except BaseException:
            session.rollback()
            raise
        finally:
            session.close()

    @staticmethod
    def _require(principal: Principal, action: str) -> None:
        if not (principal.roles & PERMISSIONS.get(action, frozenset())):
            raise PermissionDeniedError(action)

    def record_denied(self, principal: Principal, action: str) -> None:
        def work(_session: Session, audit: AuditRecorder) -> None:
            audit.record(
                tenant_id=principal.tenant_id,
                actor_id=principal.user_id,
                case_id=None,
                event_type=AuditEventType.ACCESS_DENIED,
            )

        self._run(work)

    # ------------------------------------------------------------------ batch files

    def load_file(
        self, principal: Principal, *, content: bytes, source: str, file_format: str
    ) -> BatchOut:
        self._require(principal, "load_batch")
        return self._run(
            lambda s, a: self._load_file(s, a, principal, content, source, file_format)
        )

    def _load_file(
        self,
        session: Session,
        audit: AuditRecorder,
        principal: Principal,
        content: bytes,
        source: str,
        file_format: str,
    ) -> BatchOut:
        now = self._clock()
        batch = self._new_batch(
            principal,
            source=safe_source_label(source),
            kind=file_format if file_format in ("csv", "parquet") else "csv",
            sha=hashlib.sha256(content).hexdigest(),
            now=now,
        )
        repo = IngestionRepository(session)
        try:
            parsed = parse(content, file_format)
        except FileRejectedError as exc:
            batch.status = "rejected"
            batch.report = {"errors": [_file_error(e) for e in exc.errors]}
            repo.add_batch(batch)
            self._audit(audit, principal, batch)
            return _batch_out(batch)

        repo.add_batch(batch)
        result = load_rows(
            session,
            tenant_id=principal.tenant_id,
            batch=batch,
            header=parsed.header,
            rows=parsed.rows,
            tokenizer=self._tokenizer,
            now=now,
        )
        _apply(batch, result)
        self._audit(audit, principal, batch)
        return _batch_out(batch)

    def _new_batch(
        self, principal: Principal, *, source: str, kind: str, sha: str, now: datetime
    ) -> IngestionBatch:
        return IngestionBatch(
            id=uuid.uuid4(),
            tenant_id=principal.tenant_id,
            source=source,
            source_kind=kind,
            schema_version=SCHEMA_VERSION,
            status="completed",
            content_sha256=sha,
            rows_total=0,
            rows_loaded=0,
            rows_duplicate=0,
            rows_quarantined=0,
            report={},
            created_by_id=principal.user_id,
            created_at=now,
        )

    @staticmethod
    def _audit(audit: AuditRecorder, principal: Principal, batch: IngestionBatch) -> None:
        audit.record(
            tenant_id=principal.tenant_id,
            actor_id=principal.user_id,
            case_id=None,
            event_type=AuditEventType.INGESTION_BATCH_LOADED,
            payload_refs=[f"batch:{batch.id}"],
        )

    # ------------------------------------------------------------------ reads

    def get_batch(self, principal: Principal, batch_id: uuid.UUID) -> BatchOut:
        self._require(principal, "read_batch")

        def work(session: Session, _audit: AuditRecorder) -> BatchOut:
            batch = IngestionRepository(session).get_batch(principal.tenant_id, batch_id)
            if batch is None:
                raise BatchNotFoundError
            return _batch_out(batch)

        return self._run(work)

    def quarantine_report(self, principal: Principal, batch_id: uuid.UUID) -> QuarantineReport:
        self._require(principal, "read_batch")

        def work(session: Session, _audit: AuditRecorder) -> QuarantineReport:
            repo = IngestionRepository(session)
            batch = repo.get_batch(principal.tenant_id, batch_id)
            if batch is None:
                raise BatchNotFoundError
            items = repo.quarantine_page(principal.tenant_id, batch_id, c.MAX_QUARANTINE_ROWS_KEPT)
            report: dict[str, Any] = batch.report or {}
            return QuarantineReport(
                batch_id=batch.id,
                total=batch.rows_quarantined,
                by_rule=dict(report.get("by_rule", {})),
                by_field=dict(report.get("by_field", {})),
                items=[
                    QuarantineItem(row_number=i.row_number, field=i.field, rule=i.rule)
                    for i in items
                ],
                truncated=batch.rows_quarantined > len({i.row_number for i in items}),
            )

        return self._run(work)

    # ------------------------------------------------------------------ REST events

    def push_event(
        self, principal: Principal, event: TransactionEvent, idempotency_key: str
    ) -> tuple[int, EventOut]:
        self._require(principal, "push_event")
        return self._run(lambda s, a: self._push_event(s, a, principal, event, idempotency_key))

    def _push_event(
        self,
        session: Session,
        audit: AuditRecorder,
        principal: Principal,
        event: TransactionEvent,
        key: str,
    ) -> tuple[int, EventOut]:
        now = self._clock()
        repo = IngestionRepository(session)
        outcome = validate_row(event.model_dump(), self._tokenizer)
        request_hash = _request_hash(outcome)

        repo.delete_keys_older_than(principal.tenant_id, now - IDEMPOTENCY_TTL)
        stored = repo.get_key(principal.tenant_id, key)
        if stored is not None:
            if stored.request_sha256 != request_hash:
                raise IdempotencyConflictError
            return stored.status_code, EventOut.model_validate(stored.response)

        batch = self._new_batch(
            principal, source=REST_SOURCE, kind="rest", sha=request_hash, now=now
        )
        repo.add_batch(batch)
        header = list(c.COLUMNS)
        raw = event.model_dump()
        result = load_rows(
            session,
            tenant_id=principal.tenant_id,
            batch=batch,
            header=header,
            rows=[[raw[name] for name in header]],
            tokenizer=self._tokenizer,
            now=now,
        )
        _apply(batch, result)
        self._audit(audit, principal, batch)

        if result.rows_loaded:
            status_code, status = 201, "accepted"
        elif result.rows_duplicate:
            status_code, status = 200, "duplicate"
        else:
            status_code, status = 422, "quarantined"
        errors = [
            {"field": item.field, "rule": item.rule}
            for item in repo.quarantine_page(principal.tenant_id, batch.id, 50)
        ]
        out = EventOut(
            txn_id=_safe_txn_ref(event.txn_id, outcome),
            batch_id=batch.id,
            status=status,  # type: ignore[arg-type]
            errors=errors,
        )
        repo.add_key(
            IdempotencyKey(
                id=uuid.uuid4(),
                tenant_id=principal.tenant_id,
                key=key,
                request_sha256=request_hash,
                status_code=status_code,
                response=json.loads(out.model_dump_json()),
                created_at=now,
            )
        )
        return status_code, out


def _request_hash(outcome: ValidRecord | list[Violation]) -> str:
    """Hash of the validated record (which holds a token, never the raw identifier)."""
    if isinstance(outcome, ValidRecord):
        return outcome.row_hash
    body = json.dumps(sorted((v.field, v.rule) for v in outcome))
    return hashlib.sha256(("invalid|" + body).encode("utf-8")).hexdigest()


def _safe_txn_ref(txn_id: str, outcome: ValidRecord | list[Violation]) -> str:
    """Echo the transaction id only when it passed validation; otherwise a fixed placeholder."""
    return txn_id if isinstance(outcome, ValidRecord) else "rejected"


def _file_error(error: FileError) -> dict[str, Any]:
    out: dict[str, Any] = {"field": error.field, "rule": error.rule}
    if error.row is not None:
        out["row"] = error.row
    return out


def _apply(batch: IngestionBatch, result: LoadResult) -> None:
    batch.rows_total = result.rows_total
    batch.rows_loaded = result.rows_loaded
    batch.rows_duplicate = result.rows_duplicate
    batch.rows_quarantined = result.quarantined_rows
    batch.status = "completed_with_quarantine" if result.quarantined_rows else "completed"
    batch.report = {
        "by_rule": dict(Counter(result.by_rule)),
        "by_field": dict(Counter(result.by_field)),
        "masked_by_field": dict(Counter(result.masked_by_field)),
    }


def _batch_out(batch: IngestionBatch) -> BatchOut:
    report: dict[str, Any] = batch.report or {}
    return BatchOut(
        id=batch.id,
        source=batch.source,
        source_kind=batch.source_kind,  # type: ignore[arg-type]
        schema_version=batch.schema_version,
        status=batch.status,  # type: ignore[arg-type]
        content_sha256=batch.content_sha256,
        rows_total=batch.rows_total,
        rows_loaded=batch.rows_loaded,
        rows_duplicate=batch.rows_duplicate,
        rows_quarantined=batch.rows_quarantined,
        quarantine_by_rule=dict(report.get("by_rule", {})),
        masked_by_field=dict(report.get("masked_by_field", {})),
        errors=list(report.get("errors", [])),
        created_at=batch.created_at,
    )
