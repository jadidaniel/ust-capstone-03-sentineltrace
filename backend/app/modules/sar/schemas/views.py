"""Request and response models of the SAR API (TECH_SPEC section 3).

Responses carry IDs, section text, hashes and codes. They never carry prompts, raw model
replies, account numbers or any identity-document value.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

DraftStatus = Literal["pending_officer_approval", "approved", "rejected", "filed"]
JobStatus = Literal["queued", "running", "succeeded", "failed"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class JobFailure(BaseModel):
    """Why a drafting job failed. Codes and section names only (FR-SAR-03)."""

    code: str
    message: str
    missing_sections: list[str] = Field(default_factory=list)
    control_id: str | None = None
    # Model text that passed the output guardrails but lacks sections. Read-only; never a draft.
    partial_text: str | None = None


class JobView(BaseModel):
    id: uuid.UUID
    case_id: uuid.UUID
    status: JobStatus
    progress: int
    attempts: int
    draft_id: uuid.UUID | None = None
    failure: JobFailure | None = None
    created_at: datetime
    updated_at: datetime


class VersionView(BaseModel):
    id: uuid.UUID
    version_no: int
    author_id: uuid.UUID
    content_hash: str
    narrative: str
    diff: str  # unified diff against the previous version; empty for version 1
    created_at: datetime


class DecisionView(BaseModel):
    decision: str
    approver_id: uuid.UUID
    sar_version_id: uuid.UUID
    decided_at: datetime


class FilingView(BaseModel):
    id: uuid.UUID
    recorded_by_id: uuid.UUID
    approver_id: uuid.UUID
    version_hash: str
    recorded_at: datetime
    transmitted: Literal[False] = False  # the system has no transmission path (FR-SAR-07)


class GuidanceCitation(BaseModel):
    """A passage the model was shown while drafting (FR-RAG-07). IDs only, no text."""

    doc_id: str
    version: int
    passage_id: str


class DraftGuidance(BaseModel):
    """Whether guidance was added to the drafting prompt, and which passages (FR-RAG-04/07)."""

    status: Literal["used", "below_floor", "no_query", "not_configured", "unavailable"] = (
        "not_configured"
    )
    passages: list[GuidanceCitation] = Field(default_factory=list)


class GuidancePassageView(BaseModel):
    doc_id: str
    version: int
    passage_id: str
    title: str
    source: str
    usage_terms: str
    text: str
    score: float


class GuidancePanelView(BaseModel):
    """Retrieval-only guidance for a case. No model produced any of this text (FR-RAG-09)."""

    status: Literal["used", "below_floor", "no_query", "not_configured", "unavailable"]
    passages: list[GuidancePassageView] = Field(default_factory=list)


class DraftView(BaseModel):
    id: uuid.UUID
    case_id: uuid.UUID
    status: DraftStatus
    requires_compliance_hitl: Literal[True] = True
    ai_generated: Literal[True] = True
    ai_label: str
    prompt_id: str
    prompt_version: str
    provider: str
    provider_label: str
    model_id: str
    current_version_no: int
    current_version_hash: str
    sections: dict[str, str]
    narrative: str
    cited_txn_ids: list[str]
    decision: DecisionView | None = None
    filing: FilingView | None = None
    legal_hold: bool
    retain_until: datetime
    created_at: datetime
    guidance: DraftGuidance = Field(default_factory=DraftGuidance)


class EditRequest(StrictModel):
    narrative: str = Field(min_length=1, max_length=8000)


class ApprovalRequest(StrictModel):
    decision: Literal["approved", "rejected"]


class LegalHoldRequest(StrictModel):
    held: bool
