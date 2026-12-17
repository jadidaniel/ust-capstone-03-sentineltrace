"""Customer risk rating and review schedule (FR-KYC-05, FR-KYC-07).

The rating is a pure function of the stored factor list and the policy, so it can be reproduced
from what was stored (``rating_from_factors``). Points, thresholds and review intervals are
configuration (``KycPolicy``); the defaults below are placeholders to confirm with Compliance.
No factor carries a customer value: a factor names a rule and the category it matched.
"""

from __future__ import annotations

import calendar
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

POLICY_VERSION = "kyc-policy-v1"
RATINGS = ("low", "medium", "high")

PRODUCTS = ("current_account", "savings", "credit_card", "loan", "trade_finance", "other")
CHANNELS = ("branch", "online", "mobile", "agent", "other")


@dataclass(frozen=True)
class KycPolicy:
    """Configurable KYC rules. Defaults are illustrative; set them per deployment."""

    review_months: Mapping[str, int] = field(
        default_factory=lambda: {"high": 12, "medium": 24, "low": 36}
    )
    high_risk_countries: frozenset[str] = frozenset({"IR", "KP", "MM"})
    medium_risk_countries: frozenset[str] = frozenset()
    country_points: Mapping[str, int] = field(default_factory=lambda: {"high": 3, "medium": 1})
    product_points: Mapping[str, int] = field(
        default_factory=lambda: {"trade_finance": 2, "credit_card": 1, "loan": 1}
    )
    channel_points: Mapping[str, int] = field(default_factory=lambda: {"online": 1, "agent": 1})
    screening_alert_points: int = 4
    image_triage_points: int = 2
    alternate_identity_points: int = 2
    pep_points: int = 3
    attestation_failed_points: int = 2
    medium_threshold: int = 2
    high_threshold: int = 5
    retention_years: int = 0  # 0: no minimum retention for KYC records; set per local rule
    version: str = POLICY_VERSION

    def validate(self) -> None:
        for rating in RATINGS:
            if self.review_months.get(rating, 0) < 1:
                raise ValueError("review_months needs a positive value for high, medium and low")
        if not 0 < self.medium_threshold <= self.high_threshold:
            raise ValueError("risk thresholds must satisfy 0 < medium <= high")
        if self.retention_years < 0:
            raise ValueError("retention_years must not be negative")


def _factor(name: str, value: str, points: int, *, forces_high: bool = False) -> dict[str, Any]:
    return {"factor": name, "value": value, "points": points, "forces_high": forces_high}


def build_factors(
    policy: KycPolicy,
    *,
    country: str,
    product: str,
    channel: str,
    pep: bool,
    screening: Mapping[str, Any],
    attestation_status: str,
) -> list[dict[str, Any]]:
    """The stored factor list: country, screening outcome, PEP, product, channel, document."""
    factors: list[dict[str, Any]] = []
    if country in policy.high_risk_countries:
        factors.append(_factor("country", "high_risk", policy.country_points.get("high", 0)))
    elif country in policy.medium_risk_countries:
        factors.append(_factor("country", "medium_risk", policy.country_points.get("medium", 0)))
    else:
        factors.append(_factor("country", "standard", 0))

    attributes = {a["attribute"]: a for a in screening.get("attributes", [])}
    text_hit = [
        m for key in ("name", "address") for m in attributes.get(key, {}).get("matches", [])
    ]
    sanctioned = any(str(m.get("list_status", "")).upper() == "SANCTIONED" for m in text_hit)
    if text_hit:
        factors.append(
            _factor(
                "screening_outcome",
                "sanctioned_list_hit" if sanctioned else "list_hit",
                policy.screening_alert_points,
                forces_high=sanctioned,
            )
        )
    else:
        factors.append(_factor("screening_outcome", "no_text_hit", 0))
    if attributes.get("image", {}).get("triggers_alert"):
        factors.append(_factor("photo_triage", "possible_match", policy.image_triage_points))
    if screening.get("alternate_identity"):
        factors.append(_factor("alternate_identity", "flagged", policy.alternate_identity_points))

    pep_listed = any(
        str(m.get("list_status", "")).upper() == "PEP"
        for a in attributes.values()
        for m in a.get("matches", [])
    )
    if pep or pep_listed:
        factors.append(
            _factor("pep_status", "listed" if pep_listed else "declared", policy.pep_points)
        )
    else:
        factors.append(_factor("pep_status", "none", 0))

    factors.append(_factor("product", product, policy.product_points.get(product, 0)))
    factors.append(_factor("channel", channel, policy.channel_points.get(channel, 0)))
    if attestation_status == "failed":
        factors.append(_factor("document_attestation", "failed", policy.attestation_failed_points))
    else:
        factors.append(_factor("document_attestation", attestation_status, 0))
    return factors


def rating_from_factors(policy: KycPolicy, factors: Sequence[Mapping[str, Any]]) -> tuple[str, int]:
    """Reproduce ``(rating, score)`` from a stored factor list."""
    score = sum(int(f["points"]) for f in factors)
    if any(f.get("forces_high") for f in factors) or score >= policy.high_threshold:
        return "high", score
    if score >= policy.medium_threshold:
        return "medium", score
    return "low", score


def add_months(day: date, months: int) -> date:
    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    month += 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def next_review_date(policy: KycPolicy, rating: str, from_day: date) -> date:
    return add_months(from_day, policy.review_months[rating])
