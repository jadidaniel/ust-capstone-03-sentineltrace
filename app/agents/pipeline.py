"""LangGraph orchestrator: TxnAnalyzerAgent -> SanctionsScreenAgent -> SARDrafterAgent (FR-10).

    START -> analyze -> screen --(findings)--> draft -> END
                          \\--(none)--> END      (no model call is spent on a clean account)

Every node runs inside the ``pipeline.investigate`` audit span, so tool, model and agent
spans nest under one case. The draft is always held for the Compliance Officer.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from app.agents.sanctions_screen import SanctionsScreenAgent, Screening
from app.agents.sar_drafter import SARDrafterAgent
from app.agents.txn_analyzer import TxnAnalysis, TxnAnalyzerAgent
from app.aml_engine import SANCTIONS_CSV, TXN_CSV
from app.audit import audit_span
from app.guardrails.middleware import GatewayState
from app.llm_router import LLMRouter
from app.sar_assistant import SARAssistant, SARDraft, SARError, safe_account_ref
from app.sar_schema import build_sar_payload, validate_sar


class InvestigationState(TypedDict, total=False):
    account_id: str
    analyst_id: str
    case_id: str
    analysis: TxnAnalysis
    screening: Screening
    draft: SARDraft
    assistant: SARAssistant
    steps: dict[str, float]  # seconds per agent


@dataclass
class PipelineResult:
    case_id: str
    account_id: str
    analysis: TxnAnalysis
    screening: Screening
    draft: SARDraft
    assistant: SARAssistant  # approve / export go through this (officer gate)
    elapsed_s: float
    step_seconds: dict[str, float] = field(default_factory=dict)

    def payload(self) -> dict[str, Any]:
        """Current SAR as schema-valid JSON (reflects approval status changes)."""
        payload = build_sar_payload(
            self.draft,
            self.analysis.findings + self.screening.findings,
            self.screening.hits,
        )
        validate_sar(payload)
        return payload


class InvestigationPipeline:
    def __init__(
        self,
        *,
        router: LLMRouter | None = None,
        officers: frozenset[str] = frozenset(),
        guard_state: GatewayState | None = None,
        txn_path: str | Path = TXN_CSV,
        sanctions_path: str | Path = SANCTIONS_CSV,
        threshold: float | None = None,
    ) -> None:
        self.analyzer = TxnAnalyzerAgent(txn_path)
        self.screener = SanctionsScreenAgent(txn_path, sanctions_path, threshold)
        self.drafter = SARDrafterAgent(router=router, officers=officers, guard_state=guard_state)
        self.graph = self._build_graph()

    # ------------------------------------------------------------------ graph
    def _build_graph(self):
        def timed(state: InvestigationState, name: str, started: float) -> dict[str, float]:
            return {**state.get("steps", {}), name: time.perf_counter() - started}

        def analyze(state: InvestigationState) -> InvestigationState:
            t = time.perf_counter()
            analysis = self.analyzer.run(state["account_id"], case_id=state["case_id"], actor=state["analyst_id"])
            return {"analysis": analysis, "steps": timed(state, self.analyzer.name, t)}

        def screen(state: InvestigationState) -> InvestigationState:
            t = time.perf_counter()
            screening = self.screener.run(state["account_id"], case_id=state["case_id"], actor=state["analyst_id"])
            return {"screening": screening, "steps": timed(state, self.screener.name, t)}

        def draft(state: InvestigationState) -> InvestigationState:
            t = time.perf_counter()
            sar, assistant = self.drafter.run(
                state["analysis"], state["screening"], analyst_id=state["analyst_id"], case_id=state["case_id"]
            )
            return {"draft": sar, "assistant": assistant, "steps": timed(state, self.drafter.name, t)}

        def route_after_screen(state: InvestigationState) -> str:
            has_findings = state["analysis"].findings or state["screening"].findings
            return "draft" if has_findings else "stop"

        graph = StateGraph(InvestigationState)
        graph.add_node("analyze", analyze)
        graph.add_node("screen", screen)
        graph.add_node("draft", draft)
        graph.add_edge(START, "analyze")
        graph.add_edge("analyze", "screen")
        graph.add_conditional_edges("screen", route_after_screen, {"draft": "draft", "stop": END})
        graph.add_edge("draft", END)
        return graph.compile()

    def mermaid(self) -> str:
        """Diagram of the graph, for docs and the demo."""
        return self.graph.get_graph().draw_mermaid()

    # ------------------------------------------------------------------ run
    def run(self, account_id: str, analyst_id: str, case_id: str | None = None) -> PipelineResult:
        case_id = case_id or f"case-{uuid.uuid4().hex[:8]}"
        started = time.perf_counter()

        with audit_span("pipeline.investigate", case_id=case_id, actor=analyst_id, account_id=account_id):
            final = self.graph.invoke(
                {"account_id": account_id, "analyst_id": analyst_id, "case_id": case_id, "steps": {}}
            )
            if "draft" not in final:
                raise SARError(f"no findings for account {safe_account_ref(account_id)}")

            result = PipelineResult(
                case_id,
                account_id,
                final["analysis"],
                final["screening"],
                final["draft"],
                final["assistant"],
                elapsed_s=time.perf_counter() - started,
                step_seconds=final["steps"],
            )
            result.payload()  # schema gate: raises if the draft is not a valid, HITL-flagged SAR
        return result
