"""Errors of the detection module. They live in schemas so the API can map them to HTTP
problems without importing the service (and through it the repository)."""

from __future__ import annotations


class DetectionNotFoundError(LookupError):
    pass


class DetectionAccessDeniedError(Exception):
    """403. ``reason`` is a rule code. The audit event has already been recorded."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class DetectionConflictError(Exception):
    """409. ``reason`` is a rule code."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class DetectionValidationError(Exception):
    """422. Names the field and the rule, never the value."""

    def __init__(self, field: str, reason: str) -> None:
        super().__init__(f"{field}:{reason}")
        self.field = field
        self.reason = reason
