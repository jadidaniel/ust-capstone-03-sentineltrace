"""List loading with versions (FR-SCR-02).

A file is identified by its source and the SHA-256 of its bytes. Loading the same bytes again
changes nothing and returns the existing version; loading a changed file creates the next
version for that source. Older versions and their entries stay, so a hit can always show the
exact list it was matched against.
"""

from __future__ import annotations

import csv
import hashlib
import io
import uuid
from datetime import date

from sqlalchemy.orm import Session

from app.modules.audit.schemas import AuditEventType, AuditRecorder
from app.modules.screening.models import (
    ENTITY_TYPE_VALUES,
    LIST_STATUS_VALUES,
    ScreeningListEntry,
    ScreeningListVersion,
)
from app.modules.screening.repository import ScreeningRepository
from app.modules.screening.schemas import ListRecord, ScreeningRuleError

REQUIRED_COLUMNS = ("entity_name", "entity_type", "list_source", "program", "country", "status")
MAX_LIST_BYTES = 20 * 1024 * 1024


def parse_list_csv(data: bytes) -> list[ListRecord]:
    """Parse and validate a list file. Errors name the row number, never the content."""
    if not data or len(data) > MAX_LIST_BYTES:
        raise ScreeningRuleError("the list file is empty or over the size limit")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ScreeningRuleError("the list file is not valid UTF-8") from None
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None or any(c not in reader.fieldnames for c in REQUIRED_COLUMNS):
        raise ScreeningRuleError("the list file is missing a required column")
    records: list[ListRecord] = []
    for number, row in enumerate(reader, start=2):
        values = {c: (row.get(c) or "").strip() for c in REQUIRED_COLUMNS}
        if not values["entity_name"] or len(values["entity_name"]) > 255:
            raise ScreeningRuleError(f"row {number}: entity_name is missing or too long")
        if values["entity_type"] not in ENTITY_TYPE_VALUES:
            raise ScreeningRuleError(f"row {number}: entity_type is not allowed")
        if values["status"] not in LIST_STATUS_VALUES:
            raise ScreeningRuleError(f"row {number}: status is not allowed")
        if not values["list_source"] or len(values["list_source"]) > 64:
            raise ScreeningRuleError(f"row {number}: list_source is missing or too long")
        records.append(ListRecord(**values))
    if not records:
        raise ScreeningRuleError("the list file has no entries")
    if len({r.list_source for r in records}) != 1:
        raise ScreeningRuleError("a list file must come from one source")
    return records


def load_list(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    data: bytes,
    list_date: date,
    actor_id: uuid.UUID | None,
    audit: AuditRecorder,
) -> tuple[ScreeningListVersion, bool]:
    """Return ``(version, created)``. ``created`` is False when these exact bytes were loaded."""
    records = parse_list_csv(data)
    source = records[0].list_source
    digest = hashlib.sha256(data).hexdigest()
    repo = ScreeningRepository(session)

    existing = repo.find_version(tenant_id, source, digest)
    if existing is not None:
        return existing, False

    version = ScreeningListVersion(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        source=source,
        version_no=repo.next_version_no(tenant_id, source),
        list_date=list_date,
        sha256=digest,
        entry_count=len(records),
    )
    entries = [
        ScreeningListEntry(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            list_version_id=version.id,
            ordinal=position,
            entity_name=record.entity_name,
            entity_type=record.entity_type,
            program=record.program,
            country=record.country,
            status=record.status,
        )
        for position, record in enumerate(records)
    ]
    repo.add_version(version, entries)
    audit.record(
        tenant_id=tenant_id,
        actor_id=actor_id,
        case_id=None,
        event_type=AuditEventType.SCREENING_LIST_LOADED,
        payload_refs=(f"screening_list_version:{version.id}",),
    )
    return version, True
