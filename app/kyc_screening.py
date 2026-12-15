"""Customer onboarding (KYC) screening: name, address, photo and document, each screened on its own.

Project guide, section 1: any single attribute (name, image, address, ID number) can trigger a match, so each
is screened independently. Policy limits: government ID numbers (Aadhaar, PAN, passport, SSN, licence) are
never requested, stored or shown, so the document check uses type, issuing country, expiry and KYC status only,
and it is a supporting signal, not an alert on its own.

Every result is an alert for a human reviewer. Nothing here accepts or rejects a customer.

Intake validation (``validate_intake``) checks every field and reports all failures at once as one
``KycInputError`` whose ``fields`` maps form field name to a plain reason. Reasons never echo the value.

- Name: Unicode letters (NFKC normalised) plus space, dot, apostrophe and hyphen; 2-100 characters; no digits,
  no doubled punctuation, no character repeated 4 or more times. Casing is kept.
- ID-number refusal: ``reject_id_numbers`` refuses name or address text that holds something shaped like a
  card number (Luhn), Aadhaar (Verhoeff), IBAN (mod-97), SSN, Indian PAN or passport number, reusing the
  guardrail detectors; a bare run of 9+ digits in a name is refused too. The value is never processed further.
- Mobile: E.164 (``+``, country code, 8-15 digits), consistent with the country for IN, GB and US; it is
  masked straight away and the raw number is dropped.
- Country and issuing country: ISO 3166-1 alpha-2 (``app.countries``).
- Document: ``DOC_RULES`` per document type (expiry and issuing country). PAN and Aadhaar appear as document
  *types* only. A past expiry on a document whose expiry is optional turns ``verified`` into ``expired`` with
  a note. ``id_verification`` records the analyst's attestation of an out-of-band check, never a number.
- Photo (customer uploads only): PNG or JPEG, at least 200x200, aspect at most 2:1, not blank, not too dark
  or bright, not blurred; re-encoded without metadata. Watchlist reference photos are not quality-checked.
"""

from __future__ import annotations

import csv
import io
import os
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageFilter, ImageStat, UnidentifiedImageError

from app.aml_engine import DATA_DIR, resolve_threshold, similarity
from app.countries import is_country
from app.kyc_nlp import address_score, name_score
from app.guardrails.middleware import _normalize_for_scan, _scrub_card_gov

WATCHLIST_CSV = DATA_DIR / "watchlist_profiles.csv"
ADDRESS_THRESHOLD_DEFAULT = 0.85
MAX_PHOTO_BYTES = 2 * 1024 * 1024
MAX_PHOTO_SIDE = 4000
MIN_PHOTO_SIDE = 200
MAX_PHOTO_ASPECT = 2.0
PHOTO_MIN_STDDEV = 12.0  # greyscale standard deviation below this is blank or flat
PHOTO_MEAN_RANGE = (20.0, 235.0)  # greyscale mean outside this is too dark or too bright
PHOTO_MIN_EDGE_VAR = 20.0  # variance of the FIND_EDGES response (at most 512 px side) below this is blurred
PHOTO_ANALYSIS_SIDE = 512
DOCUMENT_TYPES = (
    "national_id", "passport", "driving_licence", "pan_card", "aadhaar_card", "utility_bill", "other",
)
KYC_STATUSES = ("pending", "verified", "expired")
ID_VERIFICATION = ("not_checked", "verified_out_of_band", "failed")
# expiry: none | required_future | recent_3m (document_expiry is the bill date) | optional
# issuing_country: a fixed code | required | optional
DOC_RULES: dict[str, dict[str, str]] = {
    "national_id": {"expiry": "optional", "issuing_country": "optional"},
    "passport": {"expiry": "required_future", "issuing_country": "required"},
    "driving_licence": {"expiry": "required_future", "issuing_country": "required"},
    "pan_card": {"expiry": "none", "issuing_country": "IN"},
    "aadhaar_card": {"expiry": "none", "issuing_country": "IN"},
    "utility_bill": {"expiry": "recent_3m", "issuing_country": "optional"},
    "other": {"expiry": "optional", "issuing_country": "optional"},
}
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"
NAME_PUNCT = " .'-"
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
E164_RE = re.compile(r"^\+[1-9]\d{7,14}$")
MOBILE_SEPARATORS_RE = re.compile(r"[ \-]")
MOBILE_RULES: dict[str, tuple[re.Pattern[str], str]] = {
    "IN": (re.compile(r"^\+91[6-9]\d{9}$"), "mobile must be an Indian mobile number: +91 then 10 digits starting 6 to 9"),
    "GB": (re.compile(r"^\+447\d{9}$"), "mobile must be a UK mobile number: +44 then 10 digits starting 7"),
    "US": (re.compile(r"^\+1[2-9]\d{9}$"), "mobile must be a US number: +1 then 10 digits"),
}
BARE_DIGITS_RE = re.compile(r"\d{9,}")
REPEAT4_RE = re.compile(r"(.)\1{3,}")
ID_NUMBER_REASON = "{field} looks like it contains an ID number; ID numbers are not collected"


class KycInputError(ValueError):
    """Invalid onboarding input. ``fields`` maps form field name to a reason; neither ever echoes the value."""

    def __init__(self, fields: dict[str, str] | str) -> None:
        if isinstance(fields, str):
            fields = {"input": fields}
        self.fields: dict[str, str] = dict(fields)
        super().__init__("; ".join(self.fields.values()))

    def as_detail(self) -> list[dict[str, str]]:
        return [{"field": f, "reason": r} for f, r in self.fields.items()]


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
    id_verification: str = "not_checked"
    notes: tuple[str, ...] = ()  # validation notes for the reviewer, e.g. a status changed to expired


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
FIELD_ORDER = (
    "full_name", "mobile", "address", "country", "document_type", "issuing_country", "document_expiry",
    "kyc_status", "id_verification",
)


def _fail(field_name: str, reason: str) -> KycInputError:
    return KycInputError({field_name: reason})


def _clean(value: Any, limit: int = 200, field: str = "value") -> str:
    """NFKC normalise, drop zero-width characters, collapse whitespace. Over-long input is refused, never cut."""
    text = re.sub(r"\s+", " ", _normalize_for_scan(str(value or ""))).strip()
    if len(text) > limit:
        raise _fail(field, f"{field} is longer than {limit} characters")
    return text


def contains_id_number(text: str, *, bare_digits: bool = False) -> bool:
    """True when ``text`` holds something shaped like a government ID, card or bank account number.

    Reuses the guardrail detectors (card with Luhn, Aadhaar with Verhoeff, IBAN with mod-97, SSN, Indian PAN,
    passport). The text is upper-cased first so a lower-case PAN is caught too. Only a yes/no leaves here.
    """
    normalised = _normalize_for_scan(text)
    if _scrub_card_gov(normalised.upper())[1]:
        return True
    return bare_digits and bool(BARE_DIGITS_RE.search(re.sub(r"[ .\-]", "", normalised)))


def reject_id_numbers(field: str, text: str, *, bare_digits: bool = False) -> None:
    """Refuse free text that contains an ID number. The error names the field and never echoes the value."""
    if text and contains_id_number(text, bare_digits=bare_digits):
        raise _fail(field, ID_NUMBER_REASON.format(field=field))


def _is_name_letter(ch: str) -> bool:
    return unicodedata.category(ch)[0] in "LM"  # letters, plus combining marks used by Indic and other scripts


def validate_name(value: Any) -> str:
    name = _clean(value, 100, "full_name")
    if not name:
        raise _fail("full_name", "full_name is required")
    reject_id_numbers("full_name", name, bare_digits=True)
    if any(ch.isdigit() for ch in name):
        raise _fail("full_name", "full_name must not contain digits")
    if any(not (_is_name_letter(ch) or ch in NAME_PUNCT) for ch in name):
        raise _fail("full_name", "full_name may contain only letters, spaces, dots, apostrophes and hyphens")
    if unicodedata.category(name[0])[0] != "L":
        raise _fail("full_name", "full_name must start with a letter")
    if len(name) < 2:
        raise _fail("full_name", "full_name must be at least 2 characters")
    if re.search(r"([.'\-])\1", name):
        raise _fail("full_name", "full_name must not repeat punctuation")
    if REPEAT4_RE.search(name.casefold()):
        raise _fail("full_name", "full_name must not repeat a character 4 or more times")
    return name


def validate_address(value: Any) -> str:
    address = _clean(value, 200, "address")
    reject_id_numbers("address", address)
    return address


def validate_country(value: Any, field: str) -> str:
    code = _clean(value, 10, field).upper()
    if code and not is_country(code):
        raise _fail(field, f"{field} must be an ISO 3166-1 alpha-2 country code")
    return code


def mask_mobile(raw: str) -> str:
    """Keep only the last four digits: ``+91 98765 43210`` -> ``+********3210``."""
    digits = re.sub(r"\D", "", raw)
    prefix = "+" if raw.strip().startswith("+") else ""
    return f"{prefix}{'*' * max(len(digits) - 4, 0)}{digits[-4:]}"


def validate_mobile(value: Any, country: str) -> str:
    """Return the masked mobile. E.164, checked against the country for IN, GB and US. The raw value is dropped."""
    text = _clean(value, 20, "mobile")
    if not text:
        return ""
    compact = MOBILE_SEPARATORS_RE.sub("", text)
    if not E164_RE.match(compact):
        raise _fail("mobile", "mobile must be in E.164 format: + then the country code and number, 8 to 15 digits")
    rule = MOBILE_RULES.get(country)
    if rule and not rule[0].match(compact):
        raise _fail("mobile", rule[1])
    return mask_mobile(compact)


def _choice(value: Any, field: str, allowed: tuple[str, ...], default: str) -> str:
    text = _clean(value, 30, field) or default
    if text not in allowed:
        raise _fail(field, f"{field} is not an allowed value")
    return text


def _parse_date(text: str) -> date:
    if not DATE_RE.match(text):
        raise _fail("document_expiry", "document_expiry must be YYYY-MM-DD")
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise _fail("document_expiry", "document_expiry is not a real date") from None


def _months_before(day: date, months: int) -> date:
    month_index = day.year * 12 + day.month - 1 - months
    year, month = divmod(month_index, 12)
    month += 1
    for d in (day.day, 30, 29, 28):  # clamp to the end of a shorter month
        try:
            return date(year, month, d)
        except ValueError:
            continue
    raise AssertionError("unreachable")


def validate_intake(form: dict[str, Any], today: date | None = None) -> CustomerIntake:
    """Validate every field; raise one ``KycInputError`` listing all failing fields, or return the intake."""
    today = today or date.today()
    errors: dict[str, str] = {}

    def run(check: Callable[[], Any], default: Any = "") -> Any:
        try:
            return check()
        except KycInputError as exc:
            errors.update(exc.fields)
            return default

    name = run(lambda: validate_name(form.get("full_name")))
    address = run(lambda: validate_address(form.get("address")))
    country = run(lambda: validate_country(form.get("country"), "country"))
    mobile_masked = run(lambda: validate_mobile(form.get("mobile"), country))
    doc_type = run(lambda: _choice(form.get("document_type"), "document_type", DOCUMENT_TYPES, "other"), None)
    kyc_status = run(lambda: _choice(form.get("kyc_status"), "kyc_status", KYC_STATUSES, "pending"), None)
    id_verification = run(
        lambda: _choice(form.get("id_verification"), "id_verification", ID_VERIFICATION, "not_checked"), None
    )
    issuing = run(lambda: validate_country(form.get("issuing_country"), "issuing_country"), None)
    expiry = run(lambda: _clean(form.get("document_expiry"), 10, "document_expiry"), None)
    expiry_date = run(lambda: _parse_date(expiry), None) if expiry else None

    notes: list[str] = []
    rule = DOC_RULES.get(doc_type or "")
    if rule and issuing is not None:
        wanted = rule["issuing_country"]
        if wanted not in ("required", "optional"):
            if not issuing:
                issuing = wanted  # the only possible issuer, e.g. IN for a PAN or Aadhaar card
            elif issuing != wanted:
                errors["issuing_country"] = f"issuing_country must be {wanted} for this document type"
        elif wanted == "required" and not issuing:
            errors["issuing_country"] = "issuing_country is required for this document type"
    if rule and "document_expiry" not in errors:
        mode = rule["expiry"]
        if mode == "none" and expiry:
            errors["document_expiry"] = "document_expiry must be empty for this document type; it does not expire"
        elif mode == "required_future":
            if not expiry:
                errors["document_expiry"] = "document_expiry is required for this document type"
            elif expiry_date <= today:
                errors["document_expiry"] = "document_expiry must be after today; the document has expired"
        elif mode == "recent_3m":
            if not expiry:
                errors["document_expiry"] = "document_expiry (the bill date) is required for a utility bill"
            elif expiry_date > today:
                errors["document_expiry"] = "document_expiry (the bill date) cannot be in the future"
            elif expiry_date < _months_before(today, 3):
                errors["document_expiry"] = "document_expiry (the bill date) must be within the last 3 months"
        elif mode == "optional" and expiry_date is not None and expiry_date < today and kyc_status == "verified":
            kyc_status = "expired"
            notes.append("kyc_status changed from verified to expired because the document has expired")

    if errors:
        ordered = {f: errors[f] for f in FIELD_ORDER if f in errors}
        ordered.update({f: r for f, r in errors.items() if f not in ordered})
        raise KycInputError(ordered)

    return CustomerIntake(
        full_name=name,
        mobile_masked=mobile_masked,
        address=address,
        country=country,
        document_type=doc_type,
        issuing_country=issuing,
        document_expiry=expiry,
        kyc_status=kyc_status,
        id_verification=id_verification,
        notes=tuple(notes),
    )


# ------------------------------------------------------------------ photo intake
def check_photo_quality(img: Image.Image) -> None:
    """Offline quality checks for a customer photo. Raises ``KycInputError`` on field ``photo``."""
    width, height = img.size
    if min(width, height) < MIN_PHOTO_SIDE:
        raise _fail("photo", f"photo is too small; it must be at least {MIN_PHOTO_SIDE}x{MIN_PHOTO_SIDE} pixels")
    if max(width, height) / min(width, height) > MAX_PHOTO_ASPECT:
        raise _fail("photo", "photo aspect ratio must be at most 2:1")
    grey = img.convert("L")
    grey.thumbnail((PHOTO_ANALYSIS_SIDE, PHOTO_ANALYSIS_SIDE))
    stat = ImageStat.Stat(grey)
    mean, stddev = stat.mean[0], stat.stddev[0]
    if mean < PHOTO_MEAN_RANGE[0]:
        raise _fail("photo", "photo is too dark")
    if mean > PHOTO_MEAN_RANGE[1]:
        raise _fail("photo", "photo is too bright")
    if stddev < PHOTO_MIN_STDDEV:
        raise _fail("photo", "photo is blank or has too little detail")
    w, h = grey.size
    edges = grey.filter(ImageFilter.FIND_EDGES).crop((1, 1, w - 1, h - 1))  # drop the filter's border ring
    if ImageStat.Stat(edges).var[0] < PHOTO_MIN_EDGE_VAR:
        raise _fail("photo", "photo is too blurred")


def sanitize_photo(raw: bytes, *, check_quality: bool = True) -> bytes:
    """Accept only PNG or JPEG under the size limit; return a re-encoded PNG with no metadata.

    ``check_quality`` runs the offline quality checks; it is meant for customer uploads. Watchlist reference
    photos are flat placeholders and are never passed through this function with quality checks on.
    """
    if not raw:
        raise _fail("photo", "photo is empty")
    if len(raw) > MAX_PHOTO_BYTES:
        raise _fail("photo", "photo is larger than 2 MB")
    if not (raw.startswith(PNG_MAGIC) or raw.startswith(JPEG_MAGIC)):
        raise _fail("photo", "photo must be a PNG or JPEG image")
    try:
        with Image.open(io.BytesIO(raw)) as img:
            img.verify()
        with Image.open(io.BytesIO(raw)) as img:
            if max(img.size) > MAX_PHOTO_SIDE:
                raise _fail("photo", "photo dimensions are too large")
            clean = img.convert("RGB")
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError):
        raise _fail("photo", "photo could not be decoded") from None
    if check_quality:
        check_photo_quality(clean)
    out = io.BytesIO()
    clean.save(out, format="PNG")  # re-encode: drops EXIF, comments and any trailing data
    return out.getvalue()


# ------------------------------------------------------------------ attribute screening
def _fold(text: str) -> str:
    """Comparison key: NFKC, casefolded, whitespace collapsed. Works for any script."""
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _normalise_address(text: str) -> str:
    return " ".join(re.sub(r"[\W_]+", " ", _fold(text)).split())  # keeps letters of any script and digits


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
            nlp, nlp_signals = name_score(full_name, text)  # reorder, initials, suffixes, phonetic spelling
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
                    "match_type": "alias" if best_on == "alias" else ("exact" if best == 1.0 else "near"),
                    "signals": list(best_signals),  # NLP techniques that fired; empty for a plain sequence match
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
        _enrich_image(screen_image(image), entries),
        screen_document(intake, entries, today),
    ]
    notes = list(intake.notes)  # e.g. a kyc_status changed to expired at validation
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
