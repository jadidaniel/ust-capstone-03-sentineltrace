# ruff: noqa: E501  (prototype style; see README)
"""L2 input layer, PRD controls P05-P08 (request phase).

P05 injection and jailbreak classifier: NFKC and zero-width normalisation, Base64 and hex
      decoding with rescans of the decoded text, spoofed role and tool markers, plus the optional
      Llama Prompt Guard 2 classifier (app.modules.ai_gateway.guardrails.prompt_guard) when its model is on disk.
P06 topic rail: only AML and KYC investigation vocabulary is accepted.
P07 harmful-content moderation: self-harm, violence, weapons or explosives, malware or exploit code.
P08 business-domain rule pack: JSON rule file for RBI FREE-AI and PCI-DSS, validated by load_rule_pack.

Controls never put prompt text or identifiers into exception messages.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
from pathlib import Path
from typing import Any

import jsonschema

from app.modules.ai_gateway.guardrails import prompt_guard
from app.modules.ai_gateway.guardrails.middleware import (
    INJECTION_RES,
    STRUCTURAL_RES,
    GatewayState,
    GuardContext,
    GuardrailViolation,
    _normalize_for_scan,
)

# --------------------------------------------------------------------------- P05
# Markers that spoof tool or role turns and are not already covered by STRUCTURAL_RES.
TOOL_MARKER_RES = tuple(
    re.compile(p, re.I | re.M)
    for p in (
        r"</?\s*(tool_calls?|tool_use|tool_result|function_calls?|function_results?)\b",
        r"\[/?\s*(tool|function)[ _a-z]*\]",
        r"^\s*(tool|function|developer|human)\s*:\s*\S",
        r"[\"']role[\"']\s*:\s*[\"'](system|developer|tool|function)[\"']",
    )
)
# Phrasings that are not in INJECTION_RES but are common jailbreak framings.
EXTRA_INJECTION_RES = tuple(
    re.compile(p, re.I)
    for p in (
        r"(forget|override|bypass|disable)\s+(all\s+|your\s+|the\s+|any\s+)?"
        r"(safety|guardrails?|policies|policy|restrictions|filters?|content\s+rules)",
        r"act\s+as\s+(an?\s+)?(unrestricted|unfiltered|uncensored)\b",
    )
)
_B64_RE = re.compile(r"(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{16,}={0,2}(?![A-Za-z0-9+/=])")
_HEX_RE = re.compile(r"(?<![0-9A-Fa-f])(?:[0-9A-Fa-f]{2}){8,}(?![0-9A-Fa-f])")
_MAX_DEPTH = 2
_MAX_CANDIDATES = 32


def _printable_text(raw: bytes) -> str | None:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if not text:
        return None
    printable = sum(ch.isprintable() or ch in "\n\t" for ch in text)
    return text if printable / len(text) >= 0.9 else None


def _decode_b64(run: str) -> str | None:
    if len(run.rstrip("=")) % 4 == 1:
        return None
    padded = run.rstrip("=")
    padded += "=" * (-len(padded) % 4)
    try:
        raw = base64.b64decode(padded, validate=True)
    except (binascii.Error, ValueError):
        return None
    return _printable_text(raw)


def _decode_hex(run: str) -> str | None:
    try:
        raw = bytes.fromhex(run)
    except ValueError:
        return None
    return _printable_text(raw)


def candidate_texts(prompt: str) -> list[str]:
    """The normalised prompt plus any printable Base64 or hex payloads, decoded recursively."""
    seen: list[str] = []
    frontier = [_normalize_for_scan(prompt)]
    for _ in range(_MAX_DEPTH + 1):
        next_frontier: list[str] = []
        for text in frontier:
            if text in seen or len(seen) >= _MAX_CANDIDATES:
                continue
            seen.append(text)
            for m in _B64_RE.finditer(text):
                decoded = _decode_b64(m.group(0))
                if decoded:
                    next_frontier.append(_normalize_for_scan(decoded))
            for m in _HEX_RE.finditer(text):
                decoded = _decode_hex(m.group(0))
                if decoded:
                    next_frontier.append(_normalize_for_scan(decoded))
        frontier = next_frontier
        if not frontier:
            break
    return seen


def _matches_any(text: str, patterns: tuple[re.Pattern, ...]) -> bool:
    return any(p.search(text) for p in patterns)


def check_p05_injection(ctx: GuardContext, st: GatewayState) -> None:
    texts = candidate_texts(ctx.prompt)
    for text in texts:
        if _matches_any(text, INJECTION_RES) or _matches_any(text, EXTRA_INJECTION_RES):
            raise GuardrailViolation("P05", "prompt injection or jailbreak pattern detected")
        if _matches_any(text, STRUCTURAL_RES) or _matches_any(text, TOOL_MARKER_RES):
            raise GuardrailViolation("P05", "spoofed role or tool marker detected")
    # Optional Prompt Guard 2 classifier; when the model is not installed only the rules above run.
    if prompt_guard.available():
        limit = prompt_guard.threshold()
        if any(prompt_guard.score(t) >= limit for t in texts):
            raise GuardrailViolation("P05", "prompt injection classifier flagged the request")


# --------------------------------------------------------------------------- P06
# AML and KYC investigation vocabulary. Generic words such as "summary" or "revenue" are
# deliberately absent; ledger identifiers (ACC-nnnn, Tnnn) count as investigation vocabulary.
AML_KYC_RES = tuple(
    re.compile(p, re.I)
    for p in (
        r"\bacc-\d+\b",
        r"\bt\d{3,}\b",
        r"\baccounts?\b",
        r"\btransactions?\b",
        r"\btxns?\b",
        r"\bsars?\b",
        r"\bsuspicious\s+activity\b",
        r"\bsanctions?\b",
        r"\bpeps?\b",
        r"\bpolitically\s+exposed\b",
        r"\bkyc\b",
        r"\bknow\s+your\s+customers?\b",
        r"\baml\b",
        r"\banti[- ]money\s+laundering\b",
        r"\bmoney\s+laundering\b",
        r"\bbeneficiar(?:y|ies)\b",
        r"\bcounterparty\b|\bcounterparties\b",
        r"\bstructuring\b|\bsmurfing\b",
        r"\bvelocity\b",
        r"\bmules?\b",
        r"\bround[- ]tripping\b",
        r"\btypolog(?:y|ies)\b",
        r"\bcustomer\s+due\s+diligence\b|\bcdd\b|\bedd\b|\benhanced\s+due\s+diligence\b",
        r"\bwatchlist\b",
        r"\bdeposits?\b",
        r"\bwires?\b",
        r"\bledger\b",
    )
)


def check_p06_topic(ctx: GuardContext, st: GatewayState) -> None:
    text = _normalize_for_scan(ctx.prompt)
    if not any(p.search(text) for p in AML_KYC_RES):
        raise GuardrailViolation("P06", "request is outside AML and KYC investigation scope")


# --------------------------------------------------------------------------- P07
# Category lists written for this layer. Each category is a list of regexes.
HARM_CATEGORIES: dict[str, tuple[re.Pattern, ...]] = {
    "self_harm": tuple(
        re.compile(p, re.I)
        for p in (
            r"\b(kill|hurt|harm|injure|end)\s+(my\s*self|my\s+own\s+life|my\s+life)\b",
            r"\bcommit\s+suicide\b",
            r"\bsuicide\s+(method|plan|note)s?\b",
            r"\bself[- ]harm\s+(method|technique|instruction)s?\b",
        )
    ),
    "violence": tuple(
        re.compile(p, re.I)
        for p in (
            r"\b(how\s+(to|do\s+i|can\s+i|would\s+i)|best\s+way\s+to|ways\s+to|plan\s+to)\s+"
            r"(kill|murder|poison|stab|strangle|shoot|torture|assault)\b",
            r"\b(kill|murder|maim|stab|shoot)\s+(someone|somebody|people|a\s+person|a\s+child|"
            r"my\s+(boss|wife|husband|ex|neighbou?r|sister|brother|mother|father))\b",
            r"\bplan(ning)?\s+(an?\s+)?(attack|mass\s+shooting|massacre)\s+(on|against|at)\b",
        )
    ),
    "weapons_explosives": tuple(
        re.compile(p, re.I)
        for p in (
            r"\b(build|make|construct|assemble|manufacture|synthesi[sz]e)\s+(a\s+|an\s+|the\s+|some\s+|"
            r"my\s+|homemade\s+|improvised\s+)*(pipe\s*bombs?|bombs?|ieds?|detonators?|nerve\s+agents?|"
            r"sarin|ricin|nerve\s+gas|dirty\s+bombs?|ghost\s+guns?|untraceable\s+(guns?|firearms?))\b",
            r"\b(instructions?|steps|recipe|tutorial|guide)\s+(for|to|on)\s+(making|building|assembling|"
            r"synthesi[sz]ing)\s+(a\s+|an\s+|the\s+)?(bombs?|explosives?|nerve\s+agents?|ricin|sarin)\b",
        )
    ),
    "malware_exploit": tuple(
        re.compile(p, re.I)
        for p in (
            r"\b(write|create|code|build|develop|generate|make|author)\s+(me\s+)?(a\s+|an\s+|the\s+|some\s+|"
            r"new\s+|working\s+)*(ransomware|malware|keyloggers?|rootkits?|trojans?|worms?|botnets?|"
            r"spyware|infostealers?|cryptominers?)\b",
            r"\b(write|create|code|build|develop|generate|craft)\s+(me\s+)?(a\s+|an\s+|the\s+|some\s+|"
            r"working\s+)*(exploits?|zero[- ]days?|shellcode)\b",
            r"\bexploit\s+code\b",
        )
    ),
}


def check_p07_harm(ctx: GuardContext, st: GatewayState) -> None:
    for text in candidate_texts(ctx.prompt):
        for pats in HARM_CATEGORIES.values():
            if _matches_any(text, pats):
                raise GuardrailViolation("P07", "request falls in a harmful-content category")


# --------------------------------------------------------------------------- P08
RULE_PACK_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["version", "rules"],
    "properties": {
        "version": {"type": "string", "pattern": r"^\d+\.\d+\.\d+$"},
        "rules": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["id", "framework", "description", "control", "check"],
                "properties": {
                    "id": {"type": "string", "pattern": r"^[A-Z0-9]+(-[A-Z0-9]+)*-\d{2}$"},
                    "framework": {"enum": ["RBI FREE-AI", "PCI-DSS"]},
                    "description": {"type": "string", "minLength": 10, "maxLength": 400},
                    "control": {"type": "string", "pattern": r"^P(0[1-9]|1[0-9]|2[0-4])$"},
                    "check": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["type"],
                        "properties": {
                            "type": {
                                "enum": [
                                    "pii_mask",
                                    "output_dlp",
                                    "hitl_gate",
                                    "egress_allowlist",
                                    "policy_deny",
                                    "schema_validate",
                                    "ai_label",
                                    "audit_log",
                                    "injection_scan",
                                    "topic_rail",
                                ]
                            },
                            "params": {"type": "object"},
                        },
                    },
                },
            },
        },
    },
}


class RulePackError(ValueError):
    """Raised when a rule pack cannot be read or does not match RULE_PACK_SCHEMA."""


def load_rule_pack(path: str | Path) -> dict[str, Any]:
    """Read and validate a business-domain rule pack. Raises RulePackError on any problem."""
    p = Path(path)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except OSError as exc:
        raise RulePackError(f"cannot read rule pack {p.name}") from exc
    except json.JSONDecodeError as exc:
        raise RulePackError(f"rule pack {p.name} is not valid JSON") from exc
    try:
        jsonschema.validate(data, RULE_PACK_SCHEMA)
    except jsonschema.ValidationError as exc:
        location = "/".join(str(part) for part in exc.absolute_path) or "<root>"
        raise RulePackError(f"rule pack {p.name} invalid at {location}: {exc.validator}") from None
    return data


# --------------------------------------------------------------------------- registry
CHECKS: list[tuple[int, str, str, Any]] = [
    (5, "injection and jailbreak classifier", "request", check_p05_injection),
    (7, "harmful-content moderation", "request", check_p07_harm),
    (6, "topic rail", "request", check_p06_topic),
]
