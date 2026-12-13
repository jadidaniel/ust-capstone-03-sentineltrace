"""Customer onboarding (KYC) screening: name, address, photo and document, each screened on its own.

Project guide, section 1: any single attribute (name, image, address, ID number) can trigger a match, so each
is screened independently. Policy limits: government ID numbers (Aadhaar, PAN, passport, SSN, licence) are
never requested, stored or shown, so the document check uses type, issuing country, expiry and KYC status only,
and it is a supporting signal, not an alert on its own.

Every result is an alert for a human reviewer. Nothing here accepts or rejects a customer.
"""

from __future__ import annotations

import csv
import io
import os
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from PIL import Image, UnidentifiedImageError

from app.aml_engine import DATA_DIR, resolve_threshold, similarity

WATCHLIST_CSV = DATA_DIR / "watchlist_profiles.csv"
ADDRESS_THRESHOLD_DEFAULT = 0.85
MAX_PHOTO_BYTES = 2 * 1024 * 1024
MAX_PHOTO_SIDE = 4000
DOCUMENT_TYPES = ("national_id", "passport", "driving_licence", "utility_bill", "other")
KYC_STATUSES = ("verified", "pending", "expired")
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"
NAME_RE = re.compile(r"^[A-Za-z][A-Za-z .'-]{0,99}$")
COUNTRY_RE = re.compile(r"^[A-Z]{2}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MOBILE_RE = re.compile(r"^\+?[0-9][0-9 ()-]{6,18}$")


class KycInputError(ValueError):
    """Invalid onboarding input. The message names the field, never the value."""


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


@dataclass(frozen=True)
class CustomerIntake:
    """What is kept after validation. The mobile number is stored masked only; the raw value is dropped."""

    full_name: str
    mobile_masked: str
    address: str
    country: str
    document_type: str
    issuing_country: str
    document_expiry: str
    kyc_status: str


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

    def as_dict(self) -> dict[str, Any]:
        return {
            "alert": self.alert,
            "reviewed_by_human_required": True,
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
def load_watchlist(path: str | Path = WATCHLIST_CSV) -> list[WatchEntry]:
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


# ------------------------------------------------------------------ intake validation
def _clean(value: Any, limit: int = 200, field: str = "value") -> str:
    """Collapse whitespace. Over-long input is refused, never silently cut short."""
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if len(text) > limit:
        raise KycInputError(f"{field} is longer than {limit} characters")
    return text


def mask_mobile(raw: str) -> str:
    """Keep only the last four digits: ``+91 98765 43210`` -> ``+**********3210``."""
    digits = re.sub(r"\D", "", raw)
    prefix = "+" if raw.strip().startswith("+") else ""
    return f"{prefix}{'*' * max(len(digits) - 4, 0)}{digits[-4:]}"


def validate_intake(form: dict[str, Any], today: date | None = None) -> CustomerIntake:
    name = _clean(form.get("full_name"), 100, "full_name")
    if not NAME_RE.match(name):
        raise KycInputError("full_name must be 1-100 letters, spaces, dots, apostrophes or hyphens")

    mobile_raw = _clean(form.get("mobile"), 20, "mobile")
    if mobile_raw:
        if not MOBILE_RE.match(mobile_raw) or not 8 <= len(re.sub(r"\D", "", mobile_raw)) <= 15:
            raise KycInputError("mobile must be 8-15 digits, optionally starting with +")
    mobile_masked = mask_mobile(mobile_raw) if mobile_raw else ""

    country = _clean(form.get("country"), 2, "country").upper()
    if country and not COUNTRY_RE.match(country):
        raise KycInputError("country must be a two-letter code")
    issuing = _clean(form.get("issuing_country"), 2, "issuing_country").upper()
    if issuing and not COUNTRY_RE.match(issuing):
        raise KycInputError("issuing_country must be a two-letter code")

    doc_type = _clean(form.get("document_type"), 30, "document_type") or "other"
    if doc_type not in DOCUMENT_TYPES:
        raise KycInputError("document_type is not an allowed value")
    kyc_status = _clean(form.get("kyc_status"), 20, "kyc_status") or "pending"
    if kyc_status not in KYC_STATUSES:
        raise KycInputError("kyc_status is not an allowed value")

    expiry = _clean(form.get("document_expiry"), 10, "document_expiry")
    if expiry:
        if not DATE_RE.match(expiry):
            raise KycInputError("document_expiry must be YYYY-MM-DD")
        try:
            date.fromisoformat(expiry)
        except ValueError:
            raise KycInputError("document_expiry is not a real date")

    return CustomerIntake(
        full_name=name,
        mobile_masked=mobile_masked,
        address=_clean(form.get("address"), 200, "address"),
        country=country,
        document_type=doc_type,
        issuing_country=issuing,
        document_expiry=expiry,
        kyc_status=kyc_status,
    )


def sanitize_photo(raw: bytes) -> bytes:
    """Accept only PNG or JPEG under the size limit; return a re-encoded PNG with no metadata."""
    if not raw:
        raise KycInputError("photo is empty")
    if len(raw) > MAX_PHOTO_BYTES:
        raise KycInputError("photo is larger than 2 MB")
    if not (raw.startswith(PNG_MAGIC) or raw.startswith(JPEG_MAGIC)):
        raise KycInputError("photo must be a PNG or JPEG image")
    try:
        with Image.open(io.BytesIO(raw)) as img:
            img.verify()
        with Image.open(io.BytesIO(raw)) as img:
            if max(img.size) > MAX_PHOTO_SIDE:
                raise KycInputError("photo dimensions are too large")
            clean = img.convert("RGB")
    except (UnidentifiedImageError, OSError, SyntaxError):
        raise KycInputError("photo could not be decoded")
    out = io.BytesIO()
    clean.save(out, format="PNG")  # re-encode: drops EXIF, comments and any trailing data
    return out.getvalue()


# ------------------------------------------------------------------ attribute screening
def _normalise_address(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text.casefold()).split())


def _address_score(a: str, b: str) -> float:
    na, nb = _normalise_address(a), _normalise_address(b)
    if not na or not nb:
        return 0.0
    ta, tb = set(na.split()), set(nb.split())
    jaccard = len(ta & tb) / len(ta | tb)
    return max(similarity(na, nb), jaccard)


def screen_name(
    full_name: str,
    entries: list[WatchEntry],
    threshold: float | None = None,
) -> AttributeResult:
    threshold = resolve_threshold(threshold)
    key = " ".join(full_name.casefold().split())
    matches = []
    for entry in entries:
        candidates = [("primary", entry.primary_name)] + [("alias", a) for a in entry.aliases]
        best_on, best_text, best = "", "", 0.0
        for kind, text in candidates:
            score = similarity(key, " ".join(text.casefold().split()))
            if score > best:
                best_on, best_text, best = kind, text, score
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
                    "match_type": "alias" if best_on == "alias" else ("exact" if best == 1.0 else "near"),
                }
            )
    matches.sort(key=lambda m: m["score"], reverse=True)
    return AttributeResult("name", bool(matches), "match" if matches else "no_match", matches)


def screen_address(address: str, entries: list[WatchEntry], threshold: float | None = None) -> AttributeResult:
    if not address:
        return AttributeResult("address", False, "not_screened", note="no address provided")
    limit = float(os.getenv("ADDRESS_MATCH_THRESHOLD") or ADDRESS_THRESHOLD_DEFAULT) if threshold is None else threshold
    if not 0 < limit <= 1:
        raise ValueError("address match threshold must be in (0, 1]")
    matches = []
    for entry in entries:
        best_text, best = "", 0.0
        for text in entry.addresses:
            score = _address_score(address, text)
            if score > best:
                best_text, best = text, score
        if best >= limit:
            matches.append(
                {
                    "entity_id": entry.entity_id,
                    "list_name": entry.primary_name,
                    "matched_text": best_text,
                    "list_status": entry.status,
                    "score": round(best, 4),
                    "match_type": "exact" if best == 1.0 else "near",
                }
            )
    matches.sort(key=lambda m: m["score"], reverse=True)
    return AttributeResult("address", bool(matches), "match" if matches else "no_match", matches)


def screen_document(intake: CustomerIntake, entries: list[WatchEntry], today: date | None = None) -> AttributeResult:
    """Supporting signal only: never raises an alert on its own (no ID numbers are used)."""
    today = today or date.today()
    notes = []
    if intake.document_expiry and date.fromisoformat(intake.document_expiry) < today:
        notes.append("document has expired")
    if intake.kyc_status == "expired":
        notes.append("KYC status is expired")
    if intake.kyc_status == "pending":
        notes.append("KYC is still pending")
    shared = sum(1 for e in entries if intake.issuing_country and intake.issuing_country in e.countries)
    if shared:
        notes.append(f"issuing country appears on {shared} list entr{'y' if shared == 1 else 'ies'}; context only")
    return AttributeResult("document", False, "supporting", note="; ".join(notes) or "no document concerns")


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


def screen_profile(
    intake: CustomerIntake,
    entries: list[WatchEntry],
    *,
    image: dict[str, Any] | None = None,
    today: date | None = None,
) -> KycResult:
    results = [
        screen_name(intake.full_name, entries),
        screen_address(intake.address, entries),
        screen_image(image),
        screen_document(intake, entries, today),
    ]
    notes = []
    # Alias detection: one list entity reached through two different attributes.
    by_entity: dict[str, set[str]] = {}
    for r in results:
        for m in r.matches:
            by_entity.setdefault(m["entity_id"], set()).add(r.attribute)
    for entity_id, attrs in sorted(by_entity.items()):
        if len(attrs) > 1:
            notes.append(f"{entity_id} matched through {', '.join(sorted(attrs))}; possible alternate identity")
    alert = any(r.triggers_alert for r in results)
    return KycResult(alert=alert, attributes=results, notes=notes)
