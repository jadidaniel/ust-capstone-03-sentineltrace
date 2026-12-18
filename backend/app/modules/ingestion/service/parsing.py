"""Read a batch file into header and rows, and check the header against the contract.

CSV and Parquet are supported. Parquet is read with DuckDB (already a dependency) from a private
temporary file that is deleted at once. Every cell is handled as text and validated later.
A header that breaks the contract rejects the whole file (FR-ING-01).
"""

import csv
import io
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import duckdb

from app.modules.ingestion.schemas import contract as c


@dataclass(frozen=True, slots=True)
class FileError:
    """A file-level problem: field name and rule code, and a row number where one applies."""

    field: str
    rule: str
    row: int | None = None


@dataclass(frozen=True, slots=True)
class ParsedFile:
    header: list[str]
    rows: list[list[str]]


class FileRejectedError(Exception):
    def __init__(self, errors: list[FileError]) -> None:
        super().__init__("file rejected")
        self.errors = errors


def parse(content: bytes, file_format: str) -> ParsedFile:
    if len(content) == 0:
        raise FileRejectedError([FileError("file", c.FILE_EMPTY)])
    if len(content) > c.MAX_FILE_BYTES:
        raise FileRejectedError([FileError("file", c.FILE_TOO_LARGE)])
    if file_format == "csv":
        parsed = _parse_csv(content)
    elif file_format == "parquet":
        parsed = _parse_parquet(content)
    else:
        raise FileRejectedError([FileError("file", c.FILE_UNSUPPORTED_FORMAT)])
    if len(parsed.rows) > c.MAX_FILE_ROWS:
        raise FileRejectedError([FileError("file", c.FILE_TOO_MANY_ROWS)])
    check_header(parsed.header)
    return parsed


def check_header(header: list[str]) -> None:
    errors: list[FileError] = []
    counts = Counter(header)
    for name in c.COLUMNS:
        if name not in counts:
            errors.append(FileError(name, c.FILE_MISSING_COLUMN))
    for name, count in counts.items():
        if count > 1:
            errors.append(FileError(_safe_name(name), c.FILE_DUPLICATE_COLUMN))
        elif name not in c.COLUMNS:
            errors.append(FileError(_safe_name(name), c.FILE_UNEXPECTED_COLUMN))
    if errors:
        raise FileRejectedError(errors)


def _safe_name(name: str) -> str:
    """A header cell is data, so echo it only when it has the shape of a column name."""
    ok = 0 < len(name) <= 64 and name.replace("_", "a").isalnum() and name.isascii()
    return name if ok else "unknown_column"


def _parse_csv(content: bytes) -> ParsedFile:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise FileRejectedError([FileError("file", c.FILE_UNREADABLE)]) from None
    try:
        reader = csv.reader(io.StringIO(text, newline=""), strict=True)
        records = list(reader)
    except csv.Error:
        raise FileRejectedError([FileError("file", c.FILE_UNREADABLE)]) from None
    if not records:
        raise FileRejectedError([FileError("file", c.FILE_EMPTY)])
    header = [cell.strip() for cell in records[0]]
    return ParsedFile(header, records[1:])


def _parse_parquet(content: bytes) -> ParsedFile:
    try:
        with tempfile.TemporaryDirectory(prefix="ingest-") as folder:
            path = Path(folder) / "batch.parquet"
            path.write_bytes(content)
            connection = duckdb.connect(":memory:")
            try:
                cursor = connection.execute("SELECT * FROM read_parquet(?)", [str(path)])
                header = [str(column[0]) for column in cursor.description]
                rows = [
                    ["" if cell is None else str(cell) for cell in record]
                    for record in cursor.fetchmany(c.MAX_FILE_ROWS + 1)
                ]
            finally:
                connection.close()
    except duckdb.Error:
        raise FileRejectedError([FileError("file", c.FILE_UNREADABLE)]) from None
    return ParsedFile(header, rows)
