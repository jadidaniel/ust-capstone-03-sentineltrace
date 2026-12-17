# ruff: noqa: ANN401, E501  (prototype style; see README)
"""L6 output controls P18, P19, P22, P23 (PRD "Guardrails: 24 controls").

Response-phase checks P18 and P19 must run on the raw LLM response, before the masking step
that prd_registry runs inside P18, so that a seeded PAN is blocked rather than silently masked. P22 and P23 are helpers the
SAR pipeline calls directly (they operate on the parsed payload, not on GuardContext).

Violation and note text carries control ids and counts only, never the matched values.
"""

from __future__ import annotations

import html
import ipaddress
import json
import re
import unicodedata
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

from app.modules.ai_gateway.guardrails.middleware import (
    AI_LABEL,
    GatewayState,
    GuardContext,
    GuardrailViolation,
    iban_ok,
    luhn_ok,
)
from app.modules.sar.schemas.sar_schema import schema_errors

# Hosts a draft may link to or embed images from. Same idea as the egress allowlist (P17).
DRAFT_LINK_ALLOWLIST = frozenset(
    {"api.anthropic.com", "llmproxy.ustrnd.com", "localhost", "127.0.0.1"}
)
INTERNAL_NETWORKS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
)

_ZERO_WIDTH = dict.fromkeys(map(ord, "​‌‍⁠﻿­"))
_CARD_CANDIDATE = re.compile(r"(?<!\d)(?:\d[ .\-]{0,2}){12,18}\d(?!\d)")
_IBAN_CANDIDATE = re.compile(
    r"(?<![A-Za-z0-9])[A-Za-z]{2}\d{2}(?:[ \-]?[A-Za-z0-9]{4}){2,7}(?:[ \-]?[A-Za-z0-9]{1,3})?"
    r"(?![A-Za-z0-9])"
)
_IPV4_CANDIDATE = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")
# ![alt](url) and [text](url), with an optional "title" after the URL. The URL may hold one
# level of balanced parentheses, so "javascript:alert(1)" is consumed as a whole.
_URL = r"((?:[^()\s]|\([^()\s]*\))+)"
_IMAGE_TAG = re.compile(rf"!\[([^\]]*)\]\(\s*{_URL}(?:\s+\"[^\"]*\")?\s*\)")
_LINK_TAG = re.compile(rf"(?<!!)\[([^\]]+)\]\(\s*{_URL}(?:\s+\"[^\"]*\")?\s*\)")


# --------------------------------------------------------------------------- P18 output DLP
def _normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text).translate(_ZERO_WIDTH)


def find_blocking_patterns(text: str) -> dict[str, int]:
    """Count Luhn-valid PANs, valid IBANs and internal IPv4 addresses in ``text``."""
    text = _normalize(text)
    pans = sum(1 for m in _CARD_CANDIDATE.finditer(text) if luhn_ok(m.group(0)))
    ibans = 0
    for m in _IBAN_CANDIDATE.finditer(text):
        raw = m.group(0)
        if any(iban_ok(raw[:end]) for end in range(len(raw), 14, -1) if raw[end - 1].isalnum()):
            ibans += 1
    internal_ips = 0
    for m in _IPV4_CANDIDATE.finditer(text):
        try:
            addr = ipaddress.IPv4Address(m.group(0))
        except ipaddress.AddressValueError:
            continue
        if any(addr in net for net in INTERNAL_NETWORKS):
            internal_ips += 1
    return {"pan": pans, "iban": ibans, "internal_ip": internal_ips}


def p18_output_dlp_block(ctx: GuardContext, st: GatewayState) -> None:
    """Block (do not redact) a draft that contains card numbers, IBANs or internal IPs."""
    hits = {k: v for k, v in find_blocking_patterns(ctx.response).items() if v}
    if hits:
        kinds = ", ".join(sorted(hits))
        raise GuardrailViolation("P18", f"draft blocked by output DLP ({kinds})")


# --------------------------------------------------------------------------- P19 link filter
def _host_allowed(url: str) -> bool:
    """True for relative URLs and for http(s) URLs whose host is on the draft allowlist."""
    parsed = urlparse(url)
    if not parsed.scheme and not parsed.netloc:
        return True  # relative path or fragment: no external host
    if parsed.scheme not in ("http", "https"):
        return False  # javascript:, data:, mailto: and similar
    host = (parsed.hostname or "").lower()
    return host in DRAFT_LINK_ALLOWLIST


def strip_untrusted_links(text: str) -> tuple[str, int]:
    """Replace external images and untrusted links with their plain-text label.

    Returns the cleaned text and the number of tags stripped.
    """
    count = 0

    def image_repl(m: re.Match) -> str:
        nonlocal count
        if _host_allowed(m.group(2)):
            return m.group(0)
        count += 1
        return m.group(1)  # alt text only, the image is never fetched

    def link_repl(m: re.Match) -> str:
        nonlocal count
        if _host_allowed(m.group(2)):
            return m.group(0)
        count += 1
        return m.group(1)

    text = _IMAGE_TAG.sub(image_repl, text)
    text = _LINK_TAG.sub(link_repl, text)
    return text, count


def p19_link_exfiltration_filter(ctx: GuardContext, st: GatewayState) -> None:
    text, stripped = strip_untrusted_links(ctx.response)
    ctx.response = text
    if stripped:
        ctx.notes.append(f"P19:stripped={stripped}")


# --------------------------------------------------------------------------- P22 schema / encoding
def html_escape_for_ui(text: str) -> str:
    """Escape draft text before it is rendered in the review UI."""
    return html.escape(text, quote=True)


def _check_payload(raw: Any) -> tuple[dict[str, Any] | None, str]:
    try:
        payload = json.loads(raw)
    except (ValueError, TypeError):
        return None, "malformed JSON"
    if not isinstance(payload, dict):
        return None, "top-level value is not an object"
    errors = schema_errors(payload)
    if errors:
        return None, f"schema violations: {len(errors)}"
    return payload, ""


def validate_or_reask(
    raw: str,
    reask: Callable[[str], str],
    max_attempts: int = 2,
) -> dict[str, Any]:
    """Parse and schema-check a SAR draft; on failure call ``reask`` and try again.

    ``max_attempts`` counts the initial output, so the default allows exactly one re-ask.
    ``reask`` receives the rejected output and must return a new candidate string; it should
    route through ``app/modules/ai_gateway/router.py``. Raises P22 once attempts are exhausted.
    """
    if max_attempts < 1:
        raise ValueError("max_attempts must be at least 1")
    current = raw
    for attempt in range(max_attempts):
        payload, _why = _check_payload(current)
        if payload is not None:
            return payload
        if attempt + 1 < max_attempts:
            current = reask(current)
    raise GuardrailViolation("P22", f"SAR output failed validation after {max_attempts} attempt(s)")


# --------------------------------------------------------------------------- P23 AI label
def add_ai_label(payload: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of ``payload`` carrying the AI-generated flag and label text."""
    labelled = dict(payload)
    labelled["ai_generated"] = True
    labelled["ai_label"] = AI_LABEL
    return labelled


# Response-phase checks. The registry (prd_registry.py) runs P18's block before its masking step.
CHECKS: list[tuple[int, str, str, Callable[[GuardContext, GatewayState], None]]] = [
    (18, "output_dlp_block", "response", p18_output_dlp_block),
    (19, "link_exfiltration_filter", "response", p19_link_exfiltration_filter),
]
