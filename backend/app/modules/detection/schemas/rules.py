"""Rule keys, parameter schemas and the built-in baseline parameters (FR-DET-01, FR-DET-03).

The baseline values are the thresholds the prototype used in ``app/aml_engine.py``. A rule
change is a new version with new parameters; nothing edits a version in place.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Final

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

RULE_STRUCTURING: Final[str] = "structuring"
RULE_VELOCITY: Final[str] = "velocity"
RULE_CARD_EXPOSURE: Final[str] = "card_data_exposure"
RULE_KEYS: Final[tuple[str, ...]] = (RULE_STRUCTURING, RULE_VELOCITY, RULE_CARD_EXPOSURE)

STATUS_DRAFT: Final[str] = "draft"
STATUS_ACTIVE: Final[str] = "active"
STATUS_SUPERSEDED: Final[str] = "superseded"
RULE_STATUSES: Final[tuple[str, ...]] = (STATUS_DRAFT, STATUS_ACTIVE, STATUS_SUPERSEDED)


class StructuringParams(BaseModel):
    """Deposits just under the reporting threshold, on consecutive days."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    low: Decimal = Field(default=Decimal("9000"), gt=0, le=Decimal("1000000"))
    high: Decimal = Field(default=Decimal("9999.99"), gt=0, le=Decimal("1000000"))
    min_run: int = Field(default=3, ge=2, le=30)  # deposits on consecutive days

    @model_validator(mode="after")
    def _ordered(self) -> StructuringParams:
        if self.low > self.high:
            raise ValueError("low_above_high")
        return self


class VelocityParams(BaseModel):
    """Many transactions inside a short window (the current day plus ``window_days`` before)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    window_days: int = Field(default=2, ge=0, le=30)
    min_txns: int = Field(default=4, ge=2, le=1000)


class CardExposureParams(BaseModel):
    """Luhn-valid card numbers in free-text memos. Nothing to tune."""

    model_config = ConfigDict(extra="forbid", frozen=True)


PARAM_MODELS: Final[dict[str, type[BaseModel]]] = {
    RULE_STRUCTURING: StructuringParams,
    RULE_VELOCITY: VelocityParams,
    RULE_CARD_EXPOSURE: CardExposureParams,
}


class RuleParamsError(ValueError):
    """The parameters are not valid for the rule. ``reason`` is a rule code, never a value."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def validate_params(rule_key: str, params: dict[str, Any]) -> dict[str, Any]:
    """Return the full parameter set as JSON-safe values, with defaults filled in."""
    model = PARAM_MODELS.get(rule_key)
    if model is None:
        raise RuleParamsError("unknown_rule_key")
    try:
        parsed = model.model_validate(params)
    except ValidationError as exc:
        # Only the error type is kept: the message can echo the submitted value.
        first = exc.errors()[0]
        reason = str(first["type"]) if first["type"] != "value_error" else "invalid_value"
        raise RuleParamsError(reason) from None
    return parsed.model_dump(mode="json")


def baseline_params(rule_key: str) -> dict[str, Any]:
    return validate_params(rule_key, {})


def version_label(rule_key: str, version_no: int) -> str:
    """The label a finding carries, for example ``structuring@v2``."""
    return f"{rule_key}@v{version_no}"
