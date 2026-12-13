"""API contract between the backend (FastAPI) and the investigator UI (Streamlit).

This file is the single source of truth for request and response shapes.
The real backend and ui/mock_api.py both use these models, so a change here
is a contract change: agree it with the team before editing.

Roles:
  investigator        can list, view and investigate assigned cases; cannot decide or file
  compliance_officer  can view every case, approve / edit / reject drafts, and file approved ones
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

Role = Literal["investigator", "compliance_officer"]
Severity = Literal["low", "medium", "high"]
Typology = Literal[
    "structuring",
    "velocity",
    "round_trip",
    "mule",
    "sanctions_match",
    "sanctions_near_match",
    "card_data_exposure",
]
Provider = Literal["claude", "ollama_fallback"]
DraftStatus = Literal["pending_officer_approval", "approved", "rejected", "filed"]
DecisionAction = Literal["approve", "edit", "reject"]

AI_LABEL = "AI-generated content: verify before relying on it."


class Health(BaseModel):
    status: Literal["ok", "degraded"]
    claude_available: bool
    ollama_available: bool
    simulated: bool = Field(default=False, description="True only on the mock API (enables demo-only controls)")


class Finding(BaseModel):
    account_id: str
    typology: Typology
    txn_ids: list[str]
    summary: str
    severity: Severity


class Transaction(BaseModel):
    """A ledger row with card numbers and other identifiers already masked."""

    txn_id: str
    date: str = Field(description="ISO date, YYYY-MM-DD")
    account_id: str
    counterparty: str
    txn_type: str
    amount_usd: float
    channel: str
    memo: str


class SanctionsHit(BaseModel):
    txn_id: str
    counterparty: str
    matched_entity: str
    list_type: Literal["SANCTIONED", "PEP"]
    score: float = Field(ge=0, le=100, description="Fuzzy match score, 0-100")
    threshold: float = Field(ge=0, le=100)


class SARSections(BaseModel):
    """The 5Ws narrative. Every section must cite txn_ids such as T001."""

    who: str = Field(min_length=1)
    what: str = Field(min_length=1)
    when: str = Field(min_length=1)
    where: str = Field(min_length=1)
    why: str = Field(min_length=1)


class SARDraft(BaseModel):
    draft_id: str
    case_id: str
    account_id: str
    sections: SARSections
    cited_txn_ids: list[str]
    grounded: bool = Field(description="True when every cited txn_id and amount matches the ledger")
    grounding_issues: list[str] = Field(default_factory=list)
    provider: Provider
    model: str
    fallback_reason: str | None = Field(
        default=None, description="Set only when provider is ollama_fallback"
    )
    requires_compliance_hitl: Literal[True] = True
    ai_generated: Literal[True] = True
    ai_label: str = AI_LABEL
    status: DraftStatus = "pending_officer_approval"
    edited_by_officer: bool = False
    drafted_by: str
    decided_by: str | None = None
    created_at: datetime


class CaseSummary(BaseModel):
    case_id: str
    account_id: str
    typologies: list[Typology]
    max_severity: Severity
    draft_status: DraftStatus | None = None


class CaseDetail(BaseModel):
    case_id: str
    account_id: str
    findings: list[Finding]
    transactions: list[Transaction]
    sanctions_hits: list[SanctionsHit]
    draft: SARDraft | None = None


class DecisionRequest(BaseModel):
    action: DecisionAction
    sections: SARSections | None = Field(
        default=None, description="Required when action is 'edit': the officer's edited narrative"
    )
    comment: str | None = Field(default=None, max_length=1000)


class FilingReceipt(BaseModel):
    """Marks an approved SAR as ready for filing. Nothing is sent to any regulator."""

    case_id: str
    draft_id: str
    status: Literal["filed"]
    filed_by: str
    export_text: str


class AuditEvent(BaseModel):
    ts: datetime
    case_id: str
    actor: str
    role: Role
    action: str
    detail: str = ""


class ErrorResponse(BaseModel):
    detail: str
