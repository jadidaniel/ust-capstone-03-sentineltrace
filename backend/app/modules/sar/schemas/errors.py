"""Errors and small shared types of the sar module.

They live in the schemas layer so the API can map them to HTTP problems without importing the
service (and through it the repository), which the import contracts forbid.
"""

from __future__ import annotations

from dataclasses import dataclass


class SarNotFoundError(LookupError):
    pass


class SarAccessDeniedError(Exception):
    """403. ``reason`` is a rule code. The audit event has already been recorded."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class SarConflictError(Exception):
    """409. ``reason`` is a rule code."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class SarGoneError(Exception):
    """410. The draft was erased."""


class SarStaleError(Exception):
    """412. The If-Match value is not the current version."""


class SarPreconditionRequiredError(Exception):
    """428. The write carried no If-Match."""


class SarValidationError(Exception):
    """422. ``field`` and ``reason`` are codes; ``missing`` names absent W sections."""

    def __init__(self, field: str, reason: str, missing: tuple[str, ...] = ()) -> None:
        super().__init__(reason)
        self.field, self.reason, self.missing = field, reason, missing


@dataclass(frozen=True)
class ExportFile:
    body: bytes
    media_type: str
    filename: str


def etag_for(version_no: int) -> str:
    return f'"{version_no}"'
