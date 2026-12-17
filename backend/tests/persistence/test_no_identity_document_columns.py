"""ADR-006: no column stores an identity-document number, in the ORM or in the migrated schema."""

import re

from sqlalchemy import Engine, inspect

import app.modules.audit.models
import app.modules.cases.models
import app.modules.identity.models
import app.modules.sar.models  # noqa: F401
from app.core.database import Base

# Name tokens that mark a document or national identifier (Aadhaar, PAN, SSN, passport,
# driving licence, IBAN) or a card number.
_ID_TOKENS = {"aadhaar", "aadhar", "pan", "ssn", "passport", "licence", "license", "iban"}
_ID_NUMBER_RE = re.compile(
    r"(^|_)(id|identity|document|doc|national|tax|card|passport|licence|license|govt|government)"
    r"_?(number|no|num)($|_)"
)


def _is_identity_number_column(name: str) -> bool:
    tokens = set(name.lower().split("_"))
    return bool(tokens & _ID_TOKENS) or _ID_NUMBER_RE.search(name.lower()) is not None


def test_detector_catches_known_identity_names() -> None:
    for name in ["passport_number", "aadhaar", "pan_card", "ssn", "document_no", "card_number"]:
        assert _is_identity_number_column(name), name


def test_detector_allows_ordinary_names() -> None:
    for name in ["account_id", "case_id", "span_count", "passage", "sequence_no", "hash"]:
        assert not _is_identity_number_column(name), name


def test_no_orm_column_is_an_identity_document_number() -> None:
    names = [
        f"{table.name}.{column.name}"
        for table in Base.metadata.sorted_tables
        for column in table.columns
    ]

    assert names
    offenders = [name for name in names if _is_identity_number_column(name.split(".", 1)[1])]
    assert offenders == []


def test_no_migrated_column_is_an_identity_document_number(sqlite_engine: Engine) -> None:
    inspector = inspect(sqlite_engine)
    offenders = [
        f"{table}.{column['name']}"
        for table in inspector.get_table_names()
        for column in inspector.get_columns(table)
        if _is_identity_number_column(column["name"])
    ]

    assert offenders == []
