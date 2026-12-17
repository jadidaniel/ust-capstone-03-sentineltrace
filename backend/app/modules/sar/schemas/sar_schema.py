# ruff: noqa: ANN401  (prototype style; see README)
"""SAR output schema, 5Ws parsing and payload building (FR-05, FR-06, guardrails #22 and #23).

``requires_compliance_hitl`` and ``ai_generated`` are pinned to ``true`` in the schema, so a
payload that tries to drop the Compliance Officer gate or the AI label fails validation.
"""

from __future__ import annotations

import re
from typing import Any

from jsonschema import Draft202012Validator

SECTIONS = ("who", "what", "when", "where", "why")
_NAMES = "who|what|when|where|why"

SAR_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "SAR draft",
    "type": "object",
    "additionalProperties": False,
    "required": [
        "case_id",
        "draft_id",
        "account_id",
        "narrative",
        "cited_txn_ids",
        "findings",
        "screening_hits",
        "provider",
        "drafted_by",
        "labels",
        "ai_generated",
        "requires_compliance_hitl",
        "status",
    ],
    "properties": {
        "case_id": {"type": "string", "minLength": 1},
        "draft_id": {"type": "string", "minLength": 1},
        "account_id": {"type": "string", "minLength": 1},
        "narrative": {
            "type": "object",
            "additionalProperties": False,
            "required": list(SECTIONS),
            "properties": {name: {"type": "string", "minLength": 1} for name in SECTIONS},
        },
        "cited_txn_ids": {
            "type": "array",
            "minItems": 1,
            "uniqueItems": True,
            "items": {"type": "string", "pattern": r"^T\d{3,}$"},
        },
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["typology", "severity", "txn_ids"],
                "properties": {
                    "typology": {"type": "string", "minLength": 1},
                    "severity": {"enum": ["low", "medium", "high"]},
                    "txn_ids": {
                        "type": "array",
                        "items": {"type": "string", "pattern": r"^T\d{3,}$"},
                    },
                    "timestamps": {
                        "type": "array",
                        "items": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}"},
                    },
                },
            },
        },
        "screening_hits": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["txn_id", "entity_name", "score", "match_type"],
                "properties": {
                    "txn_id": {"type": "string", "pattern": r"^T\d{3,}$"},
                    "entity_name": {"type": "string", "minLength": 1},
                    "score": {"type": "number", "minimum": 0, "maximum": 1},
                    "match_type": {"enum": ["exact", "near"]},
                },
            },
        },
        "provider": {"type": "string", "minLength": 1},
        "drafted_by": {"type": "string", "minLength": 1},
        "labels": {"type": "array", "minItems": 1, "items": {"type": "string", "minLength": 1}},
        "ai_generated": {"const": True},
        "requires_compliance_hitl": {"const": True},
        "status": {"enum": ["pending_officer_approval", "approved", "rejected"]},
        "approved_by": {"type": ["string", "null"]},
    },
}

_VALIDATOR = Draft202012Validator(SAR_SCHEMA)

# "Who:", "**Who:**", "**Who**:" (inline or line-start) ...
_INLINE_LABEL = re.compile(rf"\b({_NAMES})\b[*_\s]*:", re.I)
# ... or a heading line that is only the label: "## Who", "**Who**", "1. Who"
_HEADING_LABEL = re.compile(rf"^[#>*_\s\d.)-]*\b({_NAMES})\b[*_\s]*$", re.I | re.M)
_LIST_NUMBER_TAIL = re.compile(r"\s+\d{1,2}[.)]$")  # "... 2." introducing the next numbered part


def parse_5ws(text: str) -> dict[str, str]:
    """Split a narrative into its labelled 5Ws parts. Missing parts are simply absent."""
    markers: list[tuple[int, int, str]] = []
    for rx in (_INLINE_LABEL, _HEADING_LABEL):
        for m in rx.finditer(text):
            markers.append((m.start(1), m.end(), m.group(1).lower()))
    markers.sort()

    seen: set[str] = set()
    ordered = []
    for marker in markers:
        if marker[2] not in seen:
            seen.add(marker[2])
            ordered.append(marker)

    sections: dict[str, str] = {}
    for i, (_, end, name) in enumerate(ordered):
        stop = ordered[i + 1][0] if i + 1 < len(ordered) else len(text)
        body = text[end:stop]
        body = body.strip(" \t\r\n*_#>")
        body = _LIST_NUMBER_TAIL.sub("", body).strip(" \t\r\n*_#>")
        if body:
            sections[name] = body
    return sections


def missing_sections(sections: dict[str, str]) -> list[str]:
    return [name for name in SECTIONS if not sections.get(name)]


def build_sar_payload(draft: Any, findings: list[Any], hits: list[Any]) -> dict[str, Any]:
    """JSON-serialisable SAR for the review UI and API. ``draft`` is a SARDraft."""
    return {
        "case_id": draft.case_id,
        "draft_id": draft.draft_id,
        "account_id": draft.account_id,
        "narrative": {name: draft.sections[name] for name in SECTIONS if name in draft.sections},
        "cited_txn_ids": list(draft.cited_txn_ids),
        "findings": [
            {
                "typology": f.typology,
                "severity": f.severity,
                "txn_ids": list(f.txn_ids),
                "timestamps": list(getattr(f, "timestamps", ())),
            }
            for f in findings
        ],
        "screening_hits": [
            {
                "txn_id": h.txn_id,
                "entity_name": h.entity_name,
                "score": h.score,
                "match_type": h.match_type,
            }
            for h in hits
        ],
        "provider": draft.provider,
        "drafted_by": draft.drafted_by,
        "labels": list(draft.labels),
        "ai_generated": True,
        "requires_compliance_hitl": draft.requires_compliance_hitl,
        "status": draft.status,
        "approved_by": draft.approved_by,
    }


def schema_errors(payload: dict[str, Any]) -> list[str]:
    """Human-readable schema violations (paths only, never the offending values)."""
    return sorted(
        f"{'/'.join(str(p) for p in e.absolute_path) or '<root>'}: {e.validator}"
        for e in _VALIDATOR.iter_errors(payload)
    )


def validate_sar(payload: dict[str, Any]) -> None:
    errors = schema_errors(payload)
    if errors:
        raise ValueError("SAR payload failed schema validation: " + "; ".join(errors))
