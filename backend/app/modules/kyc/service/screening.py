"""Attribute screening for KYC onboarding (FR-KYC-02), ported from the prototype.

Name (with aliases), address, document context and photo are each screened on their own.
Every result is a lead for a human reviewer; nothing here accepts or rejects a customer.
"""

from __future__ import annotations

import csv
import os
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from app.modules.kyc.service.matching import address_score, name_score
from app.modules.kyc.service.validation import CustomerIntake

ADDRESS_THRESHOLD_DEFAULT = 0.85
NEAR_MATCH_RATIO = 0.9
SANCTIONS_THRESHOLD_ENV = "SANCTIONS_MATCH_THRESHOLD"


def similarity(folded_a: str, folded_b: str) -> float:
    """Shared name score: 1.0 for an exact (already casefolded) match, else a sequence ratio."""
    return 1.0 if folded_a == folded_b else SequenceMatcher(None, folded_a, folded_b).ratio()


def resolve_threshold(threshold: float | None = None) -> float:
    """Explicit value, else SANCTIONS_MATCH_THRESHOLD, else the default. Must be in (0, 1]."""
    value = (
        threshold
        if threshold is not None
        else float(os.getenv(SANCTIONS_THRESHOLD_ENV) or NEAR_MATCH_RATIO)
    )
    if not 0 < value <= 1:
        raise ValueError("sanctions match threshold must be in (0, 1]")
    return value


@dataclass(frozen=True)
class WatchEntry:
    entity_id: str
    primary_name: str
    aliases: tuple[str, ...]
    addresses: tuple[str, ...]
    countries: tuple[str, ...]
    entity_type: str
    status: str
    photo_file: str


@dataclass
class AttributeResult:
    attribute: str  # name | address | image | document
    triggers_alert: bool
    status: str  # match | no_match | supporting | not_screened
    matches: list[dict[str, Any]] = field(default_factory=list)
    note: str = ""


@dataclass
class KycResult:
    alert: bool
    attributes: list[AttributeResult]
    notes: list[str]
    alternate_identity: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "alert": self.alert,
            "reviewed_by_human_required": True,
            "alternate_identity": self.alternate_identity,
            "attributes": [
                {
                    "attribute": a.attribute,
                    "triggers_alert": a.triggers_alert,
                    "status": a.status,
                    "matches": a.matches,
                    "note": a.note,
                }
                for a in self.attributes
            ],
            "notes": self.notes,
        }


# ------------------------------------------------------------------ watchlist
def load_watchlist(path: str | Path) -> list[WatchEntry]:
    with Path(path).open(encoding="utf-8", newline="") as fh:
        return [
            WatchEntry(
                entity_id=row["entity_id"],
                primary_name=row["primary_name"],
                aliases=tuple(a for a in row["aliases"].split("|") if a),
                addresses=tuple(a for a in row["addresses"].split("|") if a),
                countries=tuple(c for c in row["countries"].split("|") if c),
                entity_type=row["entity_type"],
                status=row["status"],
                photo_file=row["photo_file"],
            )
            for row in csv.DictReader(fh)
        ]


# ------------------------------------------------------------------ attribute screening
def _fold(text: str) -> str:
    """Comparison key: NFKC, casefolded, whitespace collapsed. Works for any script."""
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _normalise_address(text: str) -> str:
    return " ".join(
        re.sub(r"[\W_]+", " ", _fold(text)).split()
    )  # keeps letters of any script and digits


def _address_score(a: str, b: str) -> float:
    return _address_match(a, b)[0]


def _address_match(a: str, b: str) -> tuple[float, tuple[str, ...]]:
    """Base score (ratio, token Jaccard) or the NLP component score, whichever is higher, plus its signals."""
    na, nb = _normalise_address(a), _normalise_address(b)
    if not na or not nb:
        return 0.0, ()
    ta, tb = set(na.split()), set(nb.split())
    jaccard = len(ta & tb) / len(ta | tb)
    base = max(similarity(na, nb), jaccard)
    nlp, signals = address_score(a, b)
    return (nlp, signals) if nlp > base else (base, ())


def screen_name(
    full_name: str,
    entries: list[WatchEntry],
    threshold: float | None = None,
) -> AttributeResult:
    threshold = resolve_threshold(threshold)
    key = _fold(full_name)
    matches = []
    for entry in entries:
        candidates = [("primary", entry.primary_name)] + [("alias", a) for a in entry.aliases]
        best_on, best_text, best, best_signals = "", "", 0.0, ()
        for kind, text in candidates:
            score, signals = similarity(key, _fold(text)), ()
            nlp, nlp_signals = name_score(
                full_name, text
            )  # reorder, initials, suffixes, phonetic spelling
            if nlp > score:
                score, signals = nlp, nlp_signals
            if score > best:
                best_on, best_text, best, best_signals = kind, text, score, signals
        if best >= threshold:
            matches.append(
                {
                    "entity_id": entry.entity_id,
                    "list_name": entry.primary_name,
                    "matched_on": best_on,
                    "matched_text": best_text,  # list text only, never the customer's input
                    "list_status": entry.status,
                    "score": round(best, 4),
                    # FR-11: any hit through an alias is reported as "alias"; primary-name hits are exact or near
                    "match_type": "alias"
                    if best_on == "alias"
                    else ("exact" if best == 1.0 else "near"),
                    "signals": list(
                        best_signals
                    ),  # NLP techniques that fired; empty for a plain sequence match
                }
            )
    matches.sort(key=lambda m: m["score"], reverse=True)
    return AttributeResult("name", bool(matches), "match" if matches else "no_match", matches)


def screen_address(
    address: str, entries: list[WatchEntry], threshold: float | None = None
) -> AttributeResult:
    if not address:
        return AttributeResult("address", False, "not_screened", note="no address provided")
    limit = (
        float(os.getenv("ADDRESS_MATCH_THRESHOLD") or ADDRESS_THRESHOLD_DEFAULT)
        if threshold is None
        else threshold
    )
    if not 0 < limit <= 1:
        raise ValueError("address match threshold must be in (0, 1]")
    matches = []
    for entry in entries:
        best_text, best, best_signals = "", 0.0, ()
        for text in entry.addresses:
            score, signals = _address_match(address, text)
            if score > best:
                best_text, best, best_signals = text, score, signals
        if best >= limit:
            matches.append(
                {
                    "entity_id": entry.entity_id,
                    "list_name": entry.primary_name,
                    "matched_text": best_text,
                    "list_status": entry.status,
                    "score": round(best, 4),
                    "match_type": "exact" if best == 1.0 else "near",
                    "signals": list(best_signals),
                }
            )
    matches.sort(key=lambda m: m["score"], reverse=True)
    return AttributeResult("address", bool(matches), "match" if matches else "no_match", matches)


def screen_document(
    intake: CustomerIntake, entries: list[WatchEntry], today: date | None = None
) -> AttributeResult:
    """Supporting signal only: never raises an alert on its own (no ID numbers are used)."""
    today = today or date.today()
    notes = []
    if intake.document_expiry and date.fromisoformat(intake.document_expiry) < today:
        notes.append("document has expired")
    if intake.kyc_status == "expired":
        notes.append("KYC status is expired")
    if intake.kyc_status == "pending":
        notes.append("KYC is still pending")
    shared = sum(
        1 for e in entries if intake.issuing_country and intake.issuing_country in e.countries
    )
    if shared:
        notes.append(
            f"issuing country appears on {shared} list entr{'y' if shared == 1 else 'ies'}; context only"
        )
    return AttributeResult(
        "document", False, "supporting", note="; ".join(notes) or "no document concerns"
    )


def screen_image(result: dict[str, Any] | None) -> AttributeResult:
    """Image result is produced by ``app.kyc_image.screen_face``; None when image screening is off."""
    if result is None:
        return AttributeResult("image", False, "not_screened", note="image screening is disabled")
    return AttributeResult(
        "image",
        bool(result.get("triggers_alert")),
        "match" if result.get("triggers_alert") else result.get("status", "no_match"),
        matches=list(result.get("matches", [])),
        note=str(result.get("note", "")),
    )


def _enrich_image(result: AttributeResult, entries: list[WatchEntry]) -> AttributeResult:
    """Give image matches the same fields as name and address matches (list name, status, score) for the reviewer."""
    by_id = {e.entity_id: e for e in entries}
    for m in result.matches:
        entry = by_id.get(m.get("entity_id", ""))
        if entry:
            m.setdefault("list_name", entry.primary_name)
            m.setdefault("list_status", entry.status)
        if "score" not in m and "confidence" in m:
            m["score"] = m["confidence"]
    return result


def screen_names(
    full_name: str, aliases: tuple[str, ...], entries: list[WatchEntry]
) -> AttributeResult:
    """Screen the name and each customer-supplied alias; keep the best hit per list entity.

    ``queried_as`` says whether the customer's name or one of the aliases produced the hit.
    """
    result = screen_name(full_name, entries)
    for match in result.matches:
        match["queried_as"] = "name"
    best: dict[str, dict[str, Any]] = {m["entity_id"]: m for m in result.matches}
    for alias in aliases:
        for match in screen_name(alias, entries).matches:
            match["queried_as"] = "alias"
            current = best.get(match["entity_id"])
            if current is None or match["score"] > current["score"]:
                best[match["entity_id"]] = match
    merged = sorted(best.values(), key=lambda m: m["score"], reverse=True)
    return AttributeResult("name", bool(merged), "match" if merged else "no_match", merged)


def screen_profile(
    intake: CustomerIntake,
    entries: list[WatchEntry],
    *,
    aliases: tuple[str, ...] = (),
    image: dict[str, Any] | None = None,
    today: date | None = None,
) -> KycResult:
    results = [
        screen_names(intake.full_name, aliases, entries),
        screen_address(intake.address, entries),
        _enrich_image(screen_image(image), entries),
        screen_document(intake, entries, today),
    ]
    notes = list(intake.notes)  # e.g. a kyc_status changed to expired at validation
    # Alias detection: one list entity reached through two different attributes.
    by_entity: dict[str, set[str]] = {}
    for r in results:
        for m in r.matches:
            by_entity.setdefault(m["entity_id"], set()).add(r.attribute)
    alternate = False
    for entity_id, attrs in sorted(by_entity.items()):
        if len(attrs) > 1:
            notes.append(
                f"{entity_id} matched through {', '.join(sorted(attrs))}; possible alternate identity"
            )
            alternate = True
        elif "name" not in attrs:
            # FR-KYC-02: a watchlist address (or face) appears under another name.
            notes.append(
                f"{entity_id} matched through {', '.join(sorted(attrs))} only, not by name; "
                "possible alternate identity"
            )
            alternate = True
    alert = any(r.triggers_alert for r in results)
    return KycResult(alert=alert, attributes=results, notes=notes, alternate_identity=alternate)
