"""Guardrail check for human-written review text (officer narrative edits).

Model drafts pass the L2 to L6 pipeline. An officer edit does not, so this module applies
the same classes of check to the text a person types. It blocks and never masks, and a
violation reason names the kind of problem, never the value.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

from app.modules.ai_gateway.guardrails.l2_input import EXTRA_INJECTION_RES, TOOL_MARKER_RES
from app.modules.ai_gateway.guardrails.l6_output import (
    DRAFT_LINK_ALLOWLIST,
    find_blocking_patterns,
    strip_untrusted_links,
)
from app.modules.ai_gateway.guardrails.middleware import (
    INJECTION_RES,
    STRUCTURAL_RES,
    GuardrailViolation,
    _normalize_for_scan,
    _scrub_card_gov,
    _scrub_email_phone,
    _scrub_secrets,
)

MAX_REVIEW_CHARS = 8000
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_HTML_TAG = re.compile(r"<\s*/?\s*[a-zA-Z!][^>]*>")
_BARE_URL = re.compile(r"(?:https?://|www\.)[^\s<>\")\]]+", re.I)


def _bare_url_blocked(text: str) -> bool:
    for m in _BARE_URL.finditer(text):
        url = m.group(0)
        if url.lower().startswith("www."):
            url = "http://" + url
        host = (urlparse(url).hostname or "").lower()
        if host not in DRAFT_LINK_ALLOWLIST:
            return True
    return False


def check_review_text(text: str) -> None:
    """Raise ``GuardrailViolation`` if officer-written text is unsafe to store."""
    if len(text) > MAX_REVIEW_CHARS:
        raise GuardrailViolation("P02", f"review text exceeds {MAX_REVIEW_CHARS} characters")
    if _CONTROL_CHARS.search(text):
        raise GuardrailViolation("P22", "review text contains a control character")

    text = _normalize_for_scan(text)

    if _HTML_TAG.search(text):
        raise GuardrailViolation("P22", "review text contains raw HTML")

    for pats in (INJECTION_RES, STRUCTURAL_RES, EXTRA_INJECTION_RES, TOOL_MARKER_RES):
        if any(p.search(text) for p in pats):
            raise GuardrailViolation(
                "P05", "review text matches an injection or role-spoof pattern"
            )

    # l6's IPv4 pattern refuses a trailing dot, so also scan with sentence-final dots removed.
    hits = find_blocking_patterns(text)
    dotless = find_blocking_patterns(re.sub(r"\.(?!\d)", " ", text))
    kinds = [k for k in hits if hits[k] or dotless[k]]
    if _scrub_card_gov(text)[1]:
        kinds.append("card_or_gov_id")
    _, emails, phones = _scrub_email_phone(text)
    if emails:
        kinds.append("email")
    if phones:
        kinds.append("phone")
    if _scrub_secrets(text)[1]:
        kinds.append("secret")
    if kinds:
        raise GuardrailViolation(
            "P18", f"review text blocked by output DLP ({', '.join(sorted(set(kinds)))})"
        )

    if strip_untrusted_links(text)[1] or _bare_url_blocked(text):
        raise GuardrailViolation("P19", "review text contains an external or untrusted link")
