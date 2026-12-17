"""Intake validation for KYC onboarding (FR-KYC-01), ported from the prototype with its logic intact.

Every field is checked and all failures are reported at once as one ``KycInputError`` whose ``fields``
maps a field name to a plain reason. Reasons never echo the value. There is no government ID number
field: ID-, card- or IBAN-shaped text in a name or address is refused without being echoed (ADR-006).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

from app.modules.ai_gateway.guardrails.middleware import _normalize_for_scan, _scrub_card_gov
from app.modules.kyc.schemas import KycInputError
from app.modules.kyc.service.countries import is_country

DOCUMENT_TYPES = (
    "national_id",
    "passport",
    "driving_licence",
    "pan_card",
    "aadhaar_card",
    "utility_bill",
    "other",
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
NAME_PUNCT = " .'-"
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
E164_RE = re.compile(r"^\+[1-9]\d{7,14}$")
MOBILE_SEPARATORS_RE = re.compile(r"[ \-]")
MOBILE_RULES: dict[str, tuple[re.Pattern[str], str]] = {
    "IN": (
        re.compile(r"^\+91[6-9]\d{9}$"),
        "mobile must be an Indian mobile number: +91 then 10 digits starting 6 to 9",
    ),
    "GB": (
        re.compile(r"^\+447\d{9}$"),
        "mobile must be a UK mobile number: +44 then 10 digits starting 7",
    ),
    "US": (re.compile(r"^\+1[2-9]\d{9}$"), "mobile must be a US number: +1 then 10 digits"),
}
BARE_DIGITS_RE = re.compile(r"\d{9,}")
REPEAT4_RE = re.compile(r"(.)\1{3,}")
ID_NUMBER_REASON = "{field} looks like it contains an ID number; ID numbers are not collected"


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
    notes: tuple[
        str, ...
    ] = ()  # validation notes for the reviewer, e.g. a status changed to expired


# ------------------------------------------------------------------ intake validation
FIELD_ORDER = (
    "full_name",
    "mobile",
    "address",
    "country",
    "document_type",
    "issuing_country",
    "document_expiry",
    "kyc_status",
    "id_verification",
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
    return (
        unicodedata.category(ch)[0] in "LM"
    )  # letters, plus combining marks used by Indic and other scripts


def validate_name(value: Any) -> str:
    name = _clean(value, 100, "full_name")
    if not name:
        raise _fail("full_name", "full_name is required")
    reject_id_numbers("full_name", name, bare_digits=True)
    if any(ch.isdigit() for ch in name):
        raise _fail("full_name", "full_name must not contain digits")
    if any(not (_is_name_letter(ch) or ch in NAME_PUNCT) for ch in name):
        raise _fail(
            "full_name", "full_name may contain only letters, spaces, dots, apostrophes and hyphens"
        )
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
        raise _fail(
            "mobile",
            "mobile must be in E.164 format: + then the country code and number, 8 to 15 digits",
        )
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
    doc_type = run(
        lambda: _choice(form.get("document_type"), "document_type", DOCUMENT_TYPES, "other"), None
    )
    kyc_status = run(
        lambda: _choice(form.get("kyc_status"), "kyc_status", KYC_STATUSES, "pending"), None
    )
    id_verification = run(
        lambda: _choice(
            form.get("id_verification"), "id_verification", ID_VERIFICATION, "not_checked"
        ),
        None,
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
                errors["issuing_country"] = (
                    f"issuing_country must be {wanted} for this document type"
                )
        elif wanted == "required" and not issuing:
            errors["issuing_country"] = "issuing_country is required for this document type"
    if rule and "document_expiry" not in errors:
        mode = rule["expiry"]
        if mode == "none" and expiry:
            errors["document_expiry"] = (
                "document_expiry must be empty for this document type; it does not expire"
            )
        elif mode == "required_future":
            if not expiry:
                errors["document_expiry"] = "document_expiry is required for this document type"
            elif expiry_date <= today:
                errors["document_expiry"] = (
                    "document_expiry must be after today; the document has expired"
                )
        elif mode == "recent_3m":
            if not expiry:
                errors["document_expiry"] = (
                    "document_expiry (the bill date) is required for a utility bill"
                )
            elif expiry_date > today:
                errors["document_expiry"] = (
                    "document_expiry (the bill date) cannot be in the future"
                )
            elif expiry_date < _months_before(today, 3):
                errors["document_expiry"] = (
                    "document_expiry (the bill date) must be within the last 3 months"
                )
        elif (
            mode == "optional"
            and expiry_date is not None
            and expiry_date < today
            and kyc_status == "verified"
        ):
            kyc_status = "expired"
            notes.append(
                "kyc_status changed from verified to expired because the document has expired"
            )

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
