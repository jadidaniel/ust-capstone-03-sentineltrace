"""DRAFT HTTP API: wraps the team's InvestigationPipeline and follows contract/schemas.py.

Status: starting point for Member 2 (FR-06). It is deliberately a thin layer: detection,
screening, drafting, masking, groundedness and the approval gate all stay in the team's
modules. This file only maps them onto the contract the UI already speaks.

Run (dev):
    SENTINELTRACE_DEV_TOKENS=1 uvicorn app.api_draft:create_app --factory --port 8001
then start the UI the usual way. Dev tokens (mock-investigator-1, mock-officer-1, ...) are the
same ones the mock API accepts. They are OFF unless SENTINELTRACE_DEV_TOKENS=1.

Real login: any HS256 JWT that app.guardrails.l1_gateway.verify_bearer accepts (P01). The role
comes from COMPLIANCE_OFFICERS (comma-separated subject ids); investigators see only the
accounts in ACCOUNT_ASSIGNMENTS_FILE ({"analyst-1": ["ACC-9042"]}). No assignment = no cases.

Known limits of this draft (see docs/API_CONTRACT.md):
  * Drafts and the API audit list live in memory; the durable audit trail is the OTel spans
    that configure_from_env() sends to AUDIT_SPAN_FILE or an OTLP collector.
  * No /dev/token issuer, no erase route (control 11), no ZDR header (control 3).
  * Not wired here: P09 per-prompt account check (the API enforces assignment per request).
  * /health reports whether an Anthropic key is set and Ollama answers; it never calls Claude.
"""

from __future__ import annotations

import contextvars
import csv
import logging
import os
import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Mapping

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException

from app.agents.pipeline import InvestigationPipeline, PipelineResult
from app.aml_engine import SANCTIONS_CSV, TXN_CSV, AMLReport, analyze, resolve_threshold
from app.audit import audit_span, configure_from_env
from app.guardrails.groundedness import TXN_ID_RE, ungrounded_amounts, ungrounded_txn_ids
from app.guardrails.l1_gateway import verify_bearer
from app.guardrails.l3_rag import AccountAssignments
from app.guardrails.middleware import (
    AI_LABEL,
    GatewayState,
    GuardrailViolation,
    _scrub_card_gov,
    _scrub_secrets,
)
from app.llm_router import LLMRouter, LLMRouterError
from app.sar_assistant import REFERENCE_AMOUNTS, SARError, _finding_document_text, _txn_document_text
from app.sar_schema import SECTIONS, missing_sections, parse_5ws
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

log = logging.getLogger(__name__)

SEVERITY_RANK = {"low": 0, "medium": 1, "high": 2}

# Dev-only identities, the same ones ui/mock_api.py accepts.
DEV_TOKENS = {
    "mock-investigator-1": "analyst-1",
    "mock-investigator-2": "analyst-2",
    "mock-officer-1": "officer-1",
}
DEV_OFFICERS = frozenset({"officer-1"})
DEV_ASSIGNMENTS = {"analyst-1": ["ACC-9042"], "analyst-2": ["ACC-1177"]}


# --------------------------------------------------------------------------- configuration
@dataclass
class ApiConfig:
    officers: frozenset[str] = frozenset()
    assignments: AccountAssignments = field(default_factory=AccountAssignments)
    oidc_secret: str | None = None  # None: verify_bearer reads OIDC_HMAC_SECRET
    dev_tokens: Mapping[str, str] = field(default_factory=dict)  # token -> user id. DEV ONLY
    txn_path: Path | str = TXN_CSV
    sanctions_path: Path | str = SANCTIONS_CSV

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> ApiConfig:
        env = os.environ if env is None else env
        dev = env.get("SENTINELTRACE_DEV_TOKENS") == "1"
        officers = frozenset(o.strip() for o in env.get("COMPLIANCE_OFFICERS", "").split(",") if o.strip())
        path = env.get("ACCOUNT_ASSIGNMENTS_FILE")
        if path:
            assignments = AccountAssignments.from_json(path)
        elif dev:
            assignments = AccountAssignments.from_dict(DEV_ASSIGNMENTS)
        else:
            assignments = AccountAssignments()  # fail closed: investigators see nothing
        if dev and not officers:
            officers = DEV_OFFICERS
        return cls(
            officers=officers,
            assignments=assignments,
            oidc_secret=env.get("OIDC_HMAC_SECRET") or None,
            dev_tokens=dict(DEV_TOKENS) if dev else {},
        )


@dataclass(frozen=True)
class User:
    user_id: str
    role: Role
    assigned_accounts: frozenset[str] | None  # None = every account (officers)


# --------------------------------------------------------------------------- remembering model details
_call_box: contextvars.ContextVar[dict | None] = contextvars.ContextVar("llm_call_box", default=None)


class RecordingRouter:
    """Delegates to a router and notes which provider/model answered and why a fallback happened.

    The team's SARDraft keeps only the provider name, but the contract also reports the model and
    the fallback reason, so this wrapper records them for the request that is running.
    """

    def __init__(self, inner: Any) -> None:
        self.inner = inner

    @property
    def claude_model(self) -> str:
        return self.inner.claude_model

    def chat(self, messages, system=None, max_tokens=1024):
        result = self.inner.chat(messages, system=system, max_tokens=max_tokens)
        box = _call_box.get()
        if box is not None:
            box.update(
                provider=getattr(result, "provider", None),
                model=getattr(result, "model", None),
                reason=getattr(result, "fallback_reason", None),
            )
        return result


# --------------------------------------------------------------------------- per-case record
@dataclass
class CaseRecord:
    result: PipelineResult
    llm: dict
    created_at: datetime
    filed: bool = False
    edited: bool = False

    @property
    def status(self) -> str:
        return "filed" if self.filed else self.result.draft.status


def _default_provider_probe() -> tuple[bool, bool]:
    claude = bool(os.getenv("ANTHROPIC_API_KEY"))
    base = (os.getenv("OLLAMA_BASE_URL") or "http://localhost:11434").rstrip("/")
    base = base.replace("//localhost", "//127.0.0.1")  # on Windows "localhost" can add ~2 s
    try:
        ollama = httpx.get(f"{base}/api/tags", timeout=1.0).status_code == 200
    except httpx.HTTPError:
        ollama = False
    return claude, ollama


def _list_types(path: Path | str) -> dict[str, str]:
    with open(path, newline="", encoding="utf-8-sig") as fh:
        return {row["entity_name"]: row["status"] for row in csv.DictReader(fh)}


# --------------------------------------------------------------------------- app factory
def create_app(
    config: ApiConfig | None = None,
    *,
    router: Any | None = None,
    guard_state: GatewayState | None = None,
    configure_audit: bool = True,
    provider_probe: Callable[[], tuple[bool, bool]] | None = None,
) -> FastAPI:
    cfg = config or ApiConfig.from_env()
    if cfg.dev_tokens:
        log.warning("DEV TOKENS ARE ENABLED: never run like this outside development")
    if configure_audit:
        configure_from_env()  # FR-09: without this, audit spans are created and silently dropped

    recorder = RecordingRouter(router or LLMRouter())
    pipeline = InvestigationPipeline(
        router=recorder,
        officers=cfg.officers,
        guard_state=guard_state,
        txn_path=cfg.txn_path,
        sanctions_path=cfg.sanctions_path,
    )
    list_types = _list_types(cfg.sanctions_path)
    probe = provider_probe or _default_provider_probe
    probe_cache: dict[str, Any] = {"at": 0.0, "value": (False, False)}

    @lru_cache(maxsize=1)
    def report() -> AMLReport:
        return analyze(cfg.txn_path, cfg.sanctions_path)

    records: dict[str, CaseRecord] = {}
    events: list[AuditEvent] = []
    case_locks: dict[str, threading.Lock] = defaultdict(threading.Lock)

    app = FastAPI(
        title="SentinelTrace AML API (draft)",
        version="0.1.0",
        description="Wraps the investigation pipeline. Shapes follow contract/schemas.py.",
    )

    # ----------------------------------------------------------------- identity
    def current_user(authorization: str | None = Header(default=None)) -> User:
        if not authorization or authorization[:7].lower() != "bearer ":
            raise HTTPException(401, "missing bearer token")
        raw = authorization[7:].strip()
        if raw in cfg.dev_tokens:
            user_id = cfg.dev_tokens[raw]
        else:
            try:
                claims = verify_bearer(raw, secret=cfg.oidc_secret)
            except GuardrailViolation:
                raise HTTPException(401, "invalid or expired token") from None
            user_id = str(claims.get("sub") or "")
            if not user_id:
                raise HTTPException(401, "invalid or expired token")
        if user_id in cfg.officers:
            return User(user_id, "compliance_officer", None)
        return User(user_id, "investigator", cfg.assignments.accounts_for(user_id))

    def require_officer(user: User = Depends(current_user)) -> User:
        if user.role != "compliance_officer":
            raise HTTPException(403, "only a Compliance Officer can do this")
        return user

    # ----------------------------------------------------------------- helpers
    def flagged_accounts() -> list[str]:
        return sorted({f.account_id for f in report().findings})

    def resolve_case(case_id: str, user: User) -> str:
        """Account for a case the user may see. Unknown and unassigned cases both give 404."""
        account = case_id.removeprefix("CASE-")
        if account not in flagged_accounts():
            raise HTTPException(404, "case not found")
        if user.assigned_accounts is not None and account not in user.assigned_accounts:
            raise HTTPException(404, "case not found")
        return account

    def audit(case_id: str, user: User, action: str, detail: str = "") -> None:
        events.append(
            AuditEvent(
                ts=datetime.now(timezone.utc),
                case_id=case_id,
                actor=user.user_id,
                role=user.role,
                action=action,
                detail=detail,
            )
        )
        with audit_span(f"api.{action}", case_id=case_id, actor=user.user_id, role=user.role):
            pass

    def contract_findings(account: str) -> list[Finding]:
        return [
            Finding(
                account_id=f.account_id,
                typology=f.typology,
                txn_ids=list(f.txn_ids),
                summary=f.summary,
                severity=f.severity,
            )
            for f in report().findings
            if f.account_id == account
        ]

    def contract_hits(account: str) -> list[SanctionsHit]:
        threshold = round(resolve_threshold() * 100, 2)
        return [
            SanctionsHit(
                txn_id=h.txn_id,
                counterparty=h.counterparty,
                matched_entity=h.entity_name,
                list_type=list_types.get(h.entity_name, "SANCTIONED"),
                score=round(h.score * 100, 2),
                threshold=threshold,
            )
            for h in report().screening_hits
            if h.account_id == account
        ]

    def draft_view(rec: CaseRecord) -> SARDraft:
        d = rec.result.draft
        fallback = d.provider != "claude"
        if fallback:
            model = rec.llm.get("model") or os.getenv("OLLAMA_MODEL") or "llama3.1:8b"
            reason = rec.llm.get("reason") or "Claude was unavailable"
        else:
            model = rec.llm.get("model") or recorder.claude_model
            reason = None
        return SARDraft(
            draft_id=d.draft_id,
            case_id=d.case_id,
            account_id=d.account_id,
            sections=SARSections(**{name: d.sections[name] for name in SECTIONS}),
            cited_txn_ids=list(d.cited_txn_ids),
            grounded=True,  # the pipeline raises instead of returning an ungrounded draft
            grounding_issues=[],
            provider="ollama_fallback" if fallback else "claude",
            model=str(model),
            fallback_reason=reason,
            drafted_by=d.drafted_by,
            decided_by=d.approved_by,
            edited_by_officer=rec.edited,
            ai_label=d.labels[0] if d.labels else AI_LABEL,
            status=rec.status,
            created_at=rec.created_at,
        )

    def check_edit(rec: CaseRecord, sections: SARSections) -> tuple[str, dict[str, str], list[str]]:
        """Re-run the team's groundedness and masking checks on an officer's edited narrative."""
        text = "\n".join(f"{name.capitalize()}: {getattr(sections, name)}" for name in SECTIONS)
        analysis, screening = rec.result.analysis, rec.result.screening
        known_ids = {t["txn_id"] for t in analysis.transactions}
        sources = [
            _txn_document_text(analysis.transactions),
            _finding_document_text(analysis.findings + screening.findings),
            *REFERENCE_AMOUNTS,
        ]
        issues = [f"unknown txn_id {t}" for t in ungrounded_txn_ids(text, known_ids)]
        if not TXN_ID_RE.search(text):
            issues.append("no txn_id cited")
        issues += [f"amount ${a} not found in the ledger" for a in ungrounded_amounts(text, sources)]
        if _scrub_card_gov(text)[1] or _scrub_secrets(text)[1]:
            issues.append("contains an identifier that must stay masked")
        parsed = parse_5ws(text)
        issues += [f"missing section {name}" for name in missing_sections(parsed)]
        return text, parsed, issues

    # ----------------------------------------------------------------- endpoints
    @app.get("/health", response_model=Health)
    def health() -> Health:
        if time.monotonic() - probe_cache["at"] > 30:  # the UI polls this on every click
            probe_cache.update(at=time.monotonic(), value=probe())
        claude, ollama = probe_cache["value"]
        return Health(status="ok" if claude and ollama else "degraded", claude_available=claude, ollama_available=ollama)

    @app.get("/cases", response_model=list[CaseSummary])
    def list_cases(user: User = Depends(current_user)) -> list[CaseSummary]:
        out = []
        for account in flagged_accounts():
            if user.assigned_accounts is not None and account not in user.assigned_accounts:
                continue
            findings = contract_findings(account)
            rec = records.get(f"CASE-{account}")
            out.append(
                CaseSummary(
                    case_id=f"CASE-{account}",
                    account_id=account,
                    typologies=sorted({f.typology for f in findings}),
                    max_severity=max((f.severity for f in findings), key=SEVERITY_RANK.__getitem__),
                    draft_status=rec.status if rec else None,
                )
            )
        return out

    @app.get("/cases/{case_id}", response_model=CaseDetail)
    def get_case(case_id: str, user: User = Depends(current_user)) -> CaseDetail:
        account = resolve_case(case_id, user)
        audit(case_id, user, "view_case")
        rec = records.get(case_id)
        return CaseDetail(
            case_id=case_id,
            account_id=account,
            findings=contract_findings(account),
            transactions=[
                Transaction(**{k: t[k] for k in Transaction.model_fields})
                for t in report().transactions
                if t["account_id"] == account
            ],
            sanctions_hits=contract_hits(account),
            draft=draft_view(rec) if rec else None,
        )

    @app.post("/cases/{case_id}/investigate", response_model=SARDraft)
    def investigate(case_id: str, user: User = Depends(current_user)) -> SARDraft:
        account = resolve_case(case_id, user)
        with case_locks[case_id]:
            existing = records.get(case_id)
            if existing and existing.status in ("pending_officer_approval", "approved", "filed"):
                raise HTTPException(409, f"case already has a draft in status {existing.status}")
            box: dict = {}
            token = _call_box.set(box)
            try:
                result = pipeline.run(account, user.user_id, case_id=case_id)
            except SARError as exc:  # guardrail block, ungrounded draft, missing sections
                audit(case_id, user, "investigate_rejected", str(exc)[:200])
                raise HTTPException(422, f"draft rejected: {exc}") from None
            except LLMRouterError:
                audit(case_id, user, "investigate_failed", "both model providers failed")
                raise HTTPException(502, "no model provider is available") from None
            finally:
                _call_box.reset(token)
            rec = CaseRecord(result, dict(box), datetime.now(timezone.utc))
            records[case_id] = rec
        view = draft_view(rec)
        audit(case_id, user, "investigate", f"draft={view.draft_id} provider={view.provider}")
        return view

    @app.post("/cases/{case_id}/decision", response_model=SARDraft)
    def decide(case_id: str, body: DecisionRequest, user: User = Depends(require_officer)) -> SARDraft:
        resolve_case(case_id, user)
        rec = records.get(case_id)
        if rec is None:
            raise HTTPException(404, "no draft for this case")
        draft = rec.result.draft
        if rec.filed or draft.status != "pending_officer_approval":
            raise HTTPException(409, f"draft is already {rec.status}")
        if draft.drafted_by == user.user_id:
            raise HTTPException(403, "the drafter cannot decide on their own SAR")

        edit: tuple[str, dict[str, str], list[str]] | None = None
        if body.action == "edit":
            if body.sections is None:
                raise HTTPException(422, "sections are required when action is 'edit'")
            text, parsed, issues = check_edit(rec, body.sections)
            if issues:
                raise HTTPException(422, "edited narrative is not grounded: " + "; ".join(issues))
            edit = (text, parsed, sorted(set(TXN_ID_RE.findall(text))))

        try:
            rec.result.assistant.approve(draft, user.user_id, decision=body.action != "reject")
        except SARError as exc:  # not a listed officer, or the drafter
            raise HTTPException(403, str(exc)) from None
        if edit is not None:
            draft.narrative, draft.sections, draft.cited_txn_ids = edit[0], edit[1], edit[2]
            rec.edited = True
        audit(case_id, user, f"decision_{body.action}", body.comment or "")
        return draft_view(rec)

    @app.post("/cases/{case_id}/file", response_model=FilingReceipt)
    def file_sar(case_id: str, user: User = Depends(require_officer)) -> FilingReceipt:
        resolve_case(case_id, user)
        rec = records.get(case_id)
        if rec is None or rec.filed or rec.result.draft.status != "approved":
            audit(case_id, user, "file_denied", "draft not approved")
            raise HTTPException(403, "filing requires Compliance Officer approval")
        draft = rec.result.draft
        export = rec.result.assistant.export(draft)
        rec.filed = True
        audit(case_id, user, "file", f"draft={draft.draft_id}")
        return FilingReceipt(
            case_id=case_id, draft_id=draft.draft_id, status="filed", filed_by=user.user_id, export_text=export
        )

    @app.get("/cases/{case_id}/audit", response_model=list[AuditEvent])
    def get_audit(case_id: str, user: User = Depends(current_user)) -> list[AuditEvent]:
        resolve_case(case_id, user)
        return [e for e in events if e.case_id == case_id]

    return app
