"""Mock backend that follows contract/schemas.py, so the UI can be built before the real API exists.

Run:   uvicorn ui.mock_api:app --port 8001 --reload
Docs:  http://localhost:8001/docs

What is real and what is mocked:
  real    transactions, findings and masking come from app.aml_engine.analyze() (no LLM involved)
  mocked  login tokens, case assignment, and the SAR narrative (canned text, no model call)

Mock-only features (the real backend must NOT expose these):
  ?simulate_outage=true on /investigate returns a draft labelled provider=ollama_fallback
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache

from fastapi import Depends, FastAPI, Header, HTTPException, Query

from app.aml_engine import AMLReport, analyze
from contract.schemas import (
    AuditEvent,
    CaseDetail,
    CaseSummary,
    DecisionRequest,
    FilingReceipt,
    Finding,
    Health,
    Role,
    SanctionsHit,
    SARDraft,
    SARSections,
    Transaction,
)

SEVERITY_RANK = {"low": 0, "medium": 1, "high": 2}
TXN_ID_RE = re.compile(r"\bT\d{3,}\b")
AMOUNT_RE = re.compile(r"\$\s?([\d,]+\.\d{2})")

app = FastAPI(
    title="SentinelTrace AML API (mock)",
    version="0.1.0",
    description="Mock of the investigator API. Shapes follow contract/schemas.py.",
)


# --------------------------------------------------------------------------- identity (mock OIDC)
@dataclass(frozen=True)
class User:
    user_id: str
    role: Role
    assigned_accounts: frozenset[str] | None  # None = every account (officers)


MOCK_TOKENS: dict[str, User] = {
    "mock-investigator-1": User("analyst-1", "investigator", frozenset({"ACC-9042"})),
    "mock-investigator-2": User("analyst-2", "investigator", frozenset({"ACC-1177"})),
    "mock-officer-1": User("officer-1", "compliance_officer", None),
}


def current_user(authorization: str | None = Header(default=None)) -> User:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "missing bearer token")
    user = MOCK_TOKENS.get(authorization.removeprefix("Bearer ").strip())
    if user is None:
        raise HTTPException(401, "invalid token")
    return user


def require_officer(user: User = Depends(current_user)) -> User:
    if user.role != "compliance_officer":
        raise HTTPException(403, "only a Compliance Officer can do this")
    return user


# --------------------------------------------------------------------------- data
@lru_cache(maxsize=1)
def report() -> AMLReport:
    return analyze()


def case_id_for(account_id: str) -> str:
    return f"CASE-{account_id}"


def flagged_accounts() -> list[str]:
    return sorted({f.account_id for f in report().findings})


def account_txns(account_id: str) -> list[dict]:
    return [t for t in report().transactions if t["account_id"] == account_id]


def account_findings(account_id: str) -> list[Finding]:
    return [
        Finding(
            account_id=f.account_id,
            typology=f.typology,
            txn_ids=list(f.txn_ids),
            summary=f.summary,
            severity=f.severity,
        )
        for f in report().findings
        if f.account_id == account_id
    ]


def sanctions_hits(findings: list[Finding], txns: list[dict]) -> list[SanctionsHit]:
    by_id = {t["txn_id"]: t for t in txns}
    hits: list[SanctionsHit] = []
    for f in findings:
        if not f.typology.startswith("sanctions"):
            continue
        for tid in f.txn_ids:
            hits.append(
                SanctionsHit(
                    txn_id=tid,
                    counterparty=by_id[tid]["counterparty"],
                    matched_entity="(see sanctions_list.csv)",
                    list_type="SANCTIONED",
                    score=100.0 if f.typology == "sanctions_match" else 90.0,
                    threshold=90.0,
                )
            )
    return hits


# --------------------------------------------------------------------------- state
_drafts: dict[str, SARDraft] = {}  # case_id -> latest draft
_audit: list[AuditEvent] = []


def reset_state() -> None:
    """Clear drafts and audit events. Used by tests."""
    _drafts.clear()
    _audit.clear()


def audit(case_id: str, user: User, action: str, detail: str = "") -> None:
    _audit.append(
        AuditEvent(
            ts=datetime.now(timezone.utc),
            case_id=case_id,
            actor=user.user_id,
            role=user.role,
            action=action,
            detail=detail,
        )
    )


def resolve_case(case_id: str, user: User) -> str:
    """Return the account for a case the user may see. Unknown and unassigned cases both give 404."""
    account = case_id.removeprefix("CASE-")
    if account not in flagged_accounts():
        raise HTTPException(404, "case not found")
    if user.assigned_accounts is not None and account not in user.assigned_accounts:
        raise HTTPException(404, "case not found")
    return account


# --------------------------------------------------------------------------- canned narratives
CANNED: dict[str, SARSections] = {
    "ACC-9042": SARSections(
        who="Account ACC-9042, held by the customer.",
        what="Four cash deposits of $9,800.00 each (T001, T002, T003, T004), totalling $39,200.00.",
        when="2026-11-02 to 2026-11-05 (T001-T004).",
        where="Branch (T001, T002, T004) and ATM (T003) channels.",
        why=(
            "Repeated deposits just below the $10,000 reporting threshold on four consecutive days "
            "are consistent with structuring (T001, T002, T003, T004)."
        ),
    ),
    "ACC-1177": SARSections(
        who="Account ACC-1177, held by the customer.",
        what="Card numbers were found in free-text memo fields of two transactions (T011, T013).",
        when="2026-11-01 (T011) and 2026-11-08 (T013).",
        where="Online card purchases (T011, T013).",
        why=(
            "Card data in memo fields is a data-handling issue that may indicate card misuse; "
            "the numbers are masked and are not repeated here (T011, T013)."
        ),
    ),
}


def check_grounding(sections: SARSections, txns: list[dict], findings: list[Finding]) -> tuple[list[str], list[str]]:
    """Return (cited txn_ids, issues). Every cited id and every $ amount must come from the ledger."""
    text = " ".join(sections.model_dump().values())
    cited = sorted(set(TXN_ID_RE.findall(text)))
    known_ids = {t["txn_id"] for t in txns}
    issues = [f"unknown txn_id {c}" for c in cited if c not in known_ids]
    if not cited:
        issues.append("no txn_id cited")

    amounts = {round(float(t["amount_usd"]), 2) for t in txns}
    by_id = {t["txn_id"]: float(t["amount_usd"]) for t in txns}
    for f in findings:  # totals of a finding's transactions are allowed too
        amounts.add(round(sum(by_id.get(i, 0.0) for i in f.txn_ids), 2))
    amounts.add(10000.00)  # the CTR threshold named in sar_guidelines.md
    for raw in AMOUNT_RE.findall(text):
        value = round(float(raw.replace(",", "")), 2)
        if value not in amounts:
            issues.append(f"amount ${raw} not found in the ledger")
    return cited, issues


# --------------------------------------------------------------------------- endpoints
@app.get("/health", response_model=Health)
def health() -> Health:
    return Health(status="ok", claude_available=True, ollama_available=True, simulated=True)


@app.get("/cases", response_model=list[CaseSummary])
def list_cases(user: User = Depends(current_user)) -> list[CaseSummary]:
    cases = []
    for account in flagged_accounts():
        if user.assigned_accounts is not None and account not in user.assigned_accounts:
            continue
        findings = account_findings(account)
        cid = case_id_for(account)
        draft = _drafts.get(cid)
        cases.append(
            CaseSummary(
                case_id=cid,
                account_id=account,
                typologies=sorted({f.typology for f in findings}),
                max_severity=max((f.severity for f in findings), key=SEVERITY_RANK.__getitem__),
                draft_status=draft.status if draft else None,
            )
        )
    return cases


@app.get("/cases/{case_id}", response_model=CaseDetail)
def get_case(case_id: str, user: User = Depends(current_user)) -> CaseDetail:
    account = resolve_case(case_id, user)
    findings = account_findings(account)
    txns = account_txns(account)
    audit(case_id, user, "view_case")
    return CaseDetail(
        case_id=case_id,
        account_id=account,
        findings=findings,
        transactions=[Transaction(**t) for t in txns],
        sanctions_hits=sanctions_hits(findings, txns),
        draft=_drafts.get(case_id),
    )


@app.post("/cases/{case_id}/investigate", response_model=SARDraft)
def investigate(
    case_id: str,
    simulate_outage: bool = Query(False, description="MOCK ONLY: pretend Claude is down"),
    user: User = Depends(current_user),
) -> SARDraft:
    account = resolve_case(case_id, user)
    existing = _drafts.get(case_id)
    if existing and existing.status in ("pending_officer_approval", "approved", "filed"):
        raise HTTPException(409, f"case already has a draft in status {existing.status}")

    findings = account_findings(account)
    txns = account_txns(account)
    sections = CANNED.get(account) or SARSections(
        who=f"Account {account}.",
        what="; ".join(f"{f.summary} ({', '.join(f.txn_ids)})" for f in findings),
        when="See cited transactions.",
        where="See cited transactions.",
        why="Flagged by the rules engine: " + ", ".join(sorted({f.typology for f in findings})) + ".",
    )
    cited, issues = check_grounding(sections, txns, findings)
    draft = SARDraft(
        draft_id=uuid.uuid4().hex[:12],
        case_id=case_id,
        account_id=account,
        sections=sections,
        cited_txn_ids=cited,
        grounded=not issues,
        grounding_issues=issues,
        provider="ollama_fallback" if simulate_outage else "claude",
        model="llama3.1:8b" if simulate_outage else "claude-sonnet-4-5",
        fallback_reason="APIConnectionError (simulated)" if simulate_outage else None,
        drafted_by=user.user_id,
        created_at=datetime.now(timezone.utc),
    )
    _drafts[case_id] = draft
    audit(case_id, user, "investigate", f"draft={draft.draft_id} provider={draft.provider}")
    return draft


@app.post("/cases/{case_id}/decision", response_model=SARDraft)
def decide(case_id: str, body: DecisionRequest, user: User = Depends(require_officer)) -> SARDraft:
    account = resolve_case(case_id, user)
    draft = _drafts.get(case_id)
    if draft is None:
        raise HTTPException(404, "no draft for this case")
    if draft.status != "pending_officer_approval":
        raise HTTPException(409, f"draft is already {draft.status}")
    if draft.drafted_by == user.user_id:
        raise HTTPException(403, "the drafter cannot decide on their own SAR")

    updates: dict = {"decided_by": user.user_id}
    if body.action == "reject":
        updates["status"] = "rejected"
    elif body.action == "approve":
        if not draft.grounded:
            raise HTTPException(409, "draft failed the groundedness check; edit or reject it")
        updates["status"] = "approved"
    else:  # edit and approve
        if body.sections is None:
            raise HTTPException(422, "sections are required when action is 'edit'")
        cited, issues = check_grounding(body.sections, account_txns(account), account_findings(account))
        if issues:
            raise HTTPException(422, "edited narrative is not grounded: " + "; ".join(issues))
        updates.update(
            sections=body.sections,
            cited_txn_ids=cited,
            grounded=True,
            grounding_issues=[],
            edited_by_officer=True,
            status="approved",
        )

    _drafts[case_id] = draft = draft.model_copy(update=updates)
    audit(case_id, user, f"decision_{body.action}", body.comment or "")
    return draft


@app.post("/cases/{case_id}/file", response_model=FilingReceipt)
def file_sar(case_id: str, user: User = Depends(require_officer)) -> FilingReceipt:
    resolve_case(case_id, user)
    draft = _drafts.get(case_id)
    if draft is None or draft.status != "approved":
        audit(case_id, user, "file_denied", "draft not approved")
        raise HTTPException(403, "filing requires Compliance Officer approval")

    s = draft.sections
    export = (
        f"SAR {draft.draft_id} - {draft.account_id}\n\n"
        f"Who: {s.who}\nWhat: {s.what}\nWhen: {s.when}\nWhere: {s.where}\nWhy: {s.why}\n\n"
        f"{draft.ai_label}\nApproved by: {draft.decided_by}"
    )
    _drafts[case_id] = draft.model_copy(update={"status": "filed"})
    audit(case_id, user, "file", f"draft={draft.draft_id}")
    return FilingReceipt(
        case_id=case_id, draft_id=draft.draft_id, status="filed", filed_by=user.user_id, export_text=export
    )


@app.get("/cases/{case_id}/audit", response_model=list[AuditEvent])
def get_audit(case_id: str, user: User = Depends(current_user)) -> list[AuditEvent]:
    resolve_case(case_id, user)
    return [e for e in _audit if e.case_id == case_id]
