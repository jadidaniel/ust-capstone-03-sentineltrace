"""Grounded SAR narrative drafting with mandatory Compliance Officer approval.

Flow:
  1. Documents for one account (masked transactions + findings) go to the guardrail pipeline.
  2. The LLM drafts a 5Ws narrative through LLMRouter (Claude, Ollama fallback).
  3. The draft is rejected unless every cited txn_id exists in the findings.
  4. The draft stays pending until a listed Compliance Officer approves it.
     The drafting analyst cannot approve their own draft, and export requires approval.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field

from app.aml_engine import AMLReport, Finding
from app.audit import audit_span
from app.guardrails.middleware import (
    AI_LABEL,
    Document,
    GatewayState,
    GuardContext,
    GuardrailPipeline,
    GuardrailViolation,
    OBOToken,
)
from app.guardrails.groundedness import TXN_ID_RE, ungrounded_amounts
from app.guardrails.l3_rag import ACCOUNT_ID_RE
from app.guardrails.review_text import check_review_text
from app.llm_router import LLMRouter
from app.sar_schema import missing_sections, parse_5ws

TENANT = "ust-aml"
NARRATIVE_MAX_TOKENS = 2000  # 900 cut verbose models off before When/Where/Why
# Regulatory figures a narrative may quote besides ledger amounts: the $10,000 currency
# transaction reporting threshold named in data/aml_rules/sar_guidelines.md.
REFERENCE_AMOUNTS = ("$10,000.00",)

PROMPT_TEMPLATE = (
    "Draft a SAR narrative in exactly five labelled parts for account {account}, in this order, each starting "
    "on its own line with its label and a colon: Who: / What: / When: / Where: / Why: . "
    "Write all five parts; keep each to two or three sentences so the whole narrative stays short. "
    "Use only the transactions and findings in the documents. Cite every fact with its txn_id, "
    "for example T001. Do not include card numbers or personal identifiers."
)


RETRY_SUFFIX = (
    " Your previous draft was missing these labelled parts: {missing}. "
    "Rewrite the whole narrative with all five parts, each on its own line starting with its label and a colon."
)


def safe_account_ref(account_id: str) -> str:
    """Account ID for messages and spans: only a ledger-shaped ID is echoed (NFR-03, no raw values)."""
    return account_id if ACCOUNT_ID_RE.fullmatch(account_id or "") else "(unrecognised account reference)"


class SARError(Exception):
    pass


class SARMissingSections(SARError):
    """The narrative parsed, but one or more of the five Ws is absent."""

    def __init__(self, message: str, missing: tuple[str, ...]) -> None:
        super().__init__(message)
        self.missing = missing


class SARDraftIncomplete(SARError):
    """Still missing Ws after the single re-ask. Carries the guard-checked text so an analyst can see why.

    Never approvable or exportable: it is not a SARDraft. The text is model output that already passed the
    output guardrails (masked); it is shown read-only.
    """

    def __init__(
        self,
        message: str,
        *,
        missing: tuple[str, ...],
        text: str,
        sections: dict[str, str],
        provider: str,
        account_id: str,
        case_id: str,
        drafted_by: str,
    ) -> None:
        super().__init__(message)
        self.missing, self.text, self.sections, self.provider = missing, text, sections, provider
        self.account_id, self.case_id, self.drafted_by = account_id, case_id, drafted_by


class SARPermissionError(SARError):
    """The caller may not review this draft (not a listed officer, or the drafter)."""


class SARStateError(SARError):
    """The draft is no longer pending, so it cannot be reviewed again."""


@dataclass
class SARDraft:
    draft_id: str
    account_id: str
    narrative: str
    cited_txn_ids: list[str]
    provider: str
    drafted_by: str
    labels: list[str] = field(default_factory=list)
    status: str = "pending_officer_approval"  # -> approved | rejected
    approved_by: str | None = None
    case_id: str = ""
    sections: dict[str, str] = field(default_factory=dict)  # parsed 5Ws parts
    requires_compliance_hitl: bool = True  # FR-06: never cleared by drafting code
    edited_by: str | None = None  # officer who last edited the narrative (re-checked)


def _txn_document_text(txns: list[dict]) -> str:
    return "\n".join(
        f"{t['txn_id']} | {t['date']} | {t['txn_type']} | {t['amount_usd']} | {t['channel']} | "
        f"{t['counterparty']} | {t['memo']}"
        for t in txns
    )


def _finding_document_text(findings: list[Finding]) -> str:
    return "\n".join(
        f"typology: {f.typology} | severity: {f.severity} | txn_ids: {', '.join(f.txn_ids)} "
        f"| timestamps: {', '.join(f.timestamps)} | {f.summary}"
        for f in findings
    )


class SARAssistant:
    def __init__(
        self,
        report: AMLReport,
        *,
        officers: frozenset[str] = frozenset(),
        router: LLMRouter | None = None,
        guard_state: GatewayState | None = None,
    ) -> None:
        self.report = report
        self.officers = officers
        self.router = router or LLMRouter()
        self.pipeline = GuardrailPipeline(guard_state or GatewayState())

    def draft(self, account_id: str, analyst_id: str, case_id: str | None = None) -> SARDraft:
        case_id = case_id or f"case-{uuid.uuid4().hex[:8]}"
        with audit_span("sar.draft", case_id=case_id, actor=analyst_id, account_id=account_id):
            return self._draft(account_id, analyst_id, case_id)

    def _draft(self, account_id: str, analyst_id: str, case_id: str) -> SARDraft:
        findings = [f for f in self.report.findings if f.account_id == account_id]
        if not findings:
            raise SARError(f"no findings for account {safe_account_ref(account_id)}")
        txns = [t for t in self.report.transactions if t["account_id"] == account_id]
        known_ids = {t["txn_id"] for t in txns} | {tid for f in findings for tid in f.txn_ids}

        txn_text, finding_text = _txn_document_text(txns), _finding_document_text(findings)
        documents = [
            Document(f"txns-{account_id}", TENANT, txn_text, frozenset({analyst_id})),
            Document(f"findings-{account_id}", TENANT, finding_text, frozenset({analyst_id})),
        ]
        def attempt(prompt: str):
            ctx = GuardContext(
                user_id=analyst_id,
                tenant_id=TENANT,
                prompt=prompt,
                role="analyst",
                action="summarize",
                model=self.router.claude_model,
                estimated_tokens=NARRATIVE_MAX_TOKENS + 1000,
                documents=documents,
                obo=OBOToken(analyst_id, "llm-router", frozenset({"summarize"}), time.time() + 300),
            )
            result = self.pipeline.run(
                ctx, lambda system, user_text: self._llm_call(system, user_text, case_id, analyst_id)
            )
            if result.status != "allowed" or result.text is None:
                raise SARError(f"guardrail {result.blocked_by}: {result.reason}")
            return result

        prompt = PROMPT_TEMPLATE.format(account=account_id)
        result = attempt(prompt)
        try:
            cited, sections = self._check_narrative(result.text, txn_text, finding_text, known_ids)
        except SARMissingSections as first:
            # One re-ask that names only the missing labels; the same guardrails run again.
            retry_prompt = prompt + RETRY_SUFFIX.format(missing=", ".join(first.missing))
            result = attempt(retry_prompt)
            try:
                cited, sections = self._check_narrative(result.text, txn_text, finding_text, known_ids)
            except SARMissingSections as second:
                raise SARDraftIncomplete(
                    str(second),
                    missing=second.missing,
                    text=result.text,
                    sections=parse_5ws(result.text),
                    provider=result.provider or "unknown",
                    account_id=account_id,
                    case_id=case_id,
                    drafted_by=analyst_id,
                ) from None
        return SARDraft(
            draft_id=uuid.uuid4().hex[:12],
            account_id=account_id,
            narrative=result.text,
            cited_txn_ids=cited,
            provider=result.provider or "unknown",
            drafted_by=analyst_id,
            labels=list(result.labels) or [AI_LABEL],
            case_id=case_id,
            sections=sections,
        )

    @staticmethod
    def _check_narrative(
        text: str, txn_text: str, finding_text: str, known_ids: set[str]
    ) -> tuple[list[str], dict[str, str]]:
        """Grounding gate shared by drafting and officer edits (#20, #22)."""
        cited = sorted(set(TXN_ID_RE.findall(text)))
        if not cited:
            raise SARError("narrative cites no transaction IDs")
        unknown = [c for c in cited if c not in known_ids]
        if unknown:
            raise SARError(f"narrative cites {len(unknown)} transaction ID(s) not in the findings")
        bad_amounts = ungrounded_amounts(text, [txn_text, finding_text, *REFERENCE_AMOUNTS])
        if bad_amounts:
            raise SARError(f"narrative states {len(bad_amounts)} amount(s) not found in the ledger")
        sections = parse_5ws(text)
        absent = missing_sections(sections)
        if absent:
            raise SARMissingSections(f"narrative is missing 5W section(s): {', '.join(absent)}", tuple(absent))
        return cited, sections

    def _llm_call(self, system: str, user_text: str, case_id: str, actor: str) -> tuple[str, str]:
        with audit_span("llm.chat", case_id=case_id, actor=actor, model=self.router.claude_model) as span:
            result = self.router.chat(
                [{"role": "user", "content": user_text}], system=system, max_tokens=NARRATIVE_MAX_TOKENS
            )
            span.set_attribute("llm.provider", result.provider)
            span.set_attribute("llm.fallback_used", bool(getattr(result, "fallback_used", False)))
            reason = getattr(result, "fallback_reason", None)
            if reason:
                span.set_attribute("llm.fallback_reason", str(reason))
            return result.text, result.provider

    def _review_gate(self, draft: SARDraft, officer_id: str) -> None:
        if draft.status != "pending_officer_approval":
            raise SARStateError(f"draft is already {draft.status}")
        if officer_id not in self.officers:
            raise SARPermissionError("only a listed Compliance Officer can approve a SAR")
        if officer_id == draft.drafted_by:
            raise SARPermissionError("the drafting analyst cannot approve their own SAR")

    def approve(self, draft: SARDraft, officer_id: str, *, decision: bool = True) -> SARDraft:
        action = "approve" if decision else "reject"
        with audit_span(
            "sar.review", case_id=draft.case_id, actor=officer_id, action=action, account_id=draft.account_id
        ):
            self._review_gate(draft, officer_id)
            draft.status = "approved" if decision else "rejected"
            draft.approved_by = officer_id
            return draft

    def edit(self, draft: SARDraft, officer_id: str, narrative: str) -> SARDraft:
        """Officer edit of the narrative. The edit is re-run through the same grounding gate
        as a model draft, so it cannot add an unknown txn_id or an amount missing from the ledger.
        Before grounding, the text goes through ``check_review_text`` (injection, HTML, DLP,
        external links), which blocks and never masks; a violation raises SARError (HTTP 400).
        The draft stays pending until the officer approves it."""
        with audit_span(
            "sar.review", case_id=draft.case_id, actor=officer_id, action="edit", account_id=draft.account_id
        ):
            self._review_gate(draft, officer_id)
            try:
                check_review_text(narrative)
            except GuardrailViolation as exc:
                raise SARError(f"guardrail {exc.control_id}: {exc.reason}") from None
            findings = [f for f in self.report.findings if f.account_id == draft.account_id]
            txns = [t for t in self.report.transactions if t["account_id"] == draft.account_id]
            known_ids = {t["txn_id"] for t in txns} | {tid for f in findings for tid in f.txn_ids}
            cited, sections = self._check_narrative(
                narrative,
                _txn_document_text(txns),
                _finding_document_text(findings),
                known_ids,
            )
            draft.narrative, draft.cited_txn_ids, draft.sections = narrative, cited, sections
            draft.edited_by = officer_id
            return draft

    def export(self, draft: SARDraft) -> str:
        if draft.status != "approved":
            raise SARError("export requires Compliance Officer approval")
        label = " ".join(draft.labels)
        edited = f"\nEdited by: {draft.edited_by}" if draft.edited_by else ""
        return f"{draft.narrative}\n\n{label}{edited}\nApproved by: {draft.approved_by}"
