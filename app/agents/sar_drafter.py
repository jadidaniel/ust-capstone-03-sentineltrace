"""SARDrafterAgent: grounded 5Ws narrative that may cite only transactions verified upstream."""

from __future__ import annotations

from app.agents.base import Agent
from app.agents.sanctions_screen import Screening
from app.agents.txn_analyzer import TxnAnalysis
from app.aml_engine import AMLReport
from app.guardrails.middleware import GatewayState
from app.llm_router import LLMRouter
from app.sar_assistant import SARAssistant, SARDraft


class SARDrafterAgent(Agent):
    name = "SARDrafterAgent"
    tools = frozenset({"draft_sar"})  # no ledger or sanctions access of its own

    def __init__(
        self,
        *,
        router: LLMRouter | None = None,
        officers: frozenset[str] = frozenset(),
        guard_state: GatewayState | None = None,
    ) -> None:
        self.router, self.officers, self.guard_state = router, officers, guard_state

    def run(
        self, analysis: TxnAnalysis, screening: Screening, *, analyst_id: str, case_id: str
    ) -> tuple[SARDraft, SARAssistant]:
        # Only what the two upstream agents verified is visible to the drafter.
        report = AMLReport(
            findings=analysis.findings + screening.findings,
            transactions=analysis.transactions,
            screening_hits=screening.hits,
        )
        assistant = SARAssistant(
            report, officers=self.officers, router=self.router, guard_state=self.guard_state
        )
        with self.use_tool("draft_sar", case_id=case_id, actor=analyst_id):
            draft = assistant.draft(analysis.account_id, analyst_id, case_id)
        return draft, assistant
