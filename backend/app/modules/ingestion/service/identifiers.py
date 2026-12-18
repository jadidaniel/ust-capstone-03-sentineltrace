"""Detect ID-shaped values and tokenize account identifiers (FR-ING-03).

Detection reuses the gateway's patterns and checksums (card Luhn, IBAN mod-97, Aadhaar Verhoeff,
SSN, PAN, passport), so ingestion and the prompt guardrails agree on what an ID looks like.

A card or IBAN used as an account identifier is replaced by an HMAC-SHA256 token at the
boundary. The token is stable (the same card always maps to the same account) and cannot be
reversed without the key. Any other ID-shaped value is never stored: the row is quarantined.
"""

import hashlib
import hmac
import re
import unicodedata
from typing import Final

from app.modules.ai_gateway.guardrails.middleware import (
    AADHAAR_RE,
    CARD_RE,
    GOV_ID_RES,
    IBAN_RE,
    _scrub_card_gov,
    aadhaar_ok,
    iban_ok,
    luhn_ok,
)

_ZERO_WIDTH: Final = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff\u00ad"))
_CARD_SHAPE: Final = re.compile(r"[0-9][0-9 .\-]{11,30}[0-9]")
TOKEN_PREFIX: Final[str] = "tok_"  # noqa: S105 (a label, not a password)


def normalize(text: str) -> str:
    """NFKC and drop zero-width characters, as the gateway does before it scans."""
    return unicodedata.normalize("NFKC", text).translate(_ZERO_WIDTH)


def identifier_kind(text: str, *, skip: frozenset[str] = frozenset()) -> str | None:
    """Return the kind of the first ID-shaped value in ``text``, or None. The value is not kept."""
    scanned = normalize(text)
    checks: list[tuple[str, bool]] = []
    if "card" not in skip:
        checks.append(("card", any(luhn_ok(m.group(0)) for m in CARD_RE.finditer(scanned))))
    if "aadhaar" not in skip:
        checks.append(
            ("aadhaar", any(aadhaar_ok(m.group(0)) for m in AADHAAR_RE.finditer(scanned)))
        )
    if "iban" not in skip:
        checks.append(("iban", any(_iban_prefix(m.group(0)) for m in IBAN_RE.finditer(scanned))))
    for label, pattern in GOV_ID_RES:
        kind = label.lower()
        if kind not in skip:
            checks.append((kind, pattern.search(scanned) is not None))
    for kind, hit in checks:
        if hit:
            return kind
    return None


def mask_identifiers(text: str) -> tuple[str, int]:
    """Replace ID-shaped values in free text with ``[REDACTED:<KIND>]``; return the count."""
    return _scrub_card_gov(text)


def _iban_prefix(raw: str) -> bool:
    return any(raw[end - 1].isalnum() and iban_ok(raw[:end]) for end in range(len(raw), 14, -1))


def account_identifier_kind(value: str) -> str | None:
    """``card`` or ``iban`` when the whole value is one, else None."""
    scanned = normalize(value).strip()
    if _CARD_SHAPE.fullmatch(scanned) and luhn_ok(scanned):
        return "card"
    if iban_ok(scanned):
        return "iban"
    return None


def _canonical(kind: str, value: str) -> str:
    return "".join(c for c in normalize(value) if c not in " .-\t").upper() + "|" + kind


class AccountTokenizer:
    """HMAC-SHA256 tokenizer. The key is a secret read from a file; it is never logged."""

    def __init__(self, key: bytes) -> None:
        if len(key) < 16:
            raise ValueError("tokenization key must be at least 16 bytes")
        self._key = key

    def token(self, kind: str, value: str) -> str:
        digest = hmac.new(self._key, _canonical(kind, value).encode("utf-8"), hashlib.sha256)
        return TOKEN_PREFIX + digest.hexdigest()[:32]
