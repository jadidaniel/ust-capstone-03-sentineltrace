"""SanctionsScreenAgent: fuzzy-match counterparties against the mock sanctions/PEP list (FR-03)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app.agents.base import Agent
from app.aml_engine import (
    SANCTIONS_CSV,
    TXN_CSV,
    Finding,
    ScreeningHit,
    hits_to_findings,
    resolve_threshold,
    screen_counterparties,
)


@dataclass
class Screening:
    account_id: str
    threshold: float
    hits: list[ScreeningHit]  # each carries its match score
    findings: list[Finding]


class SanctionsScreenAgent(Agent):
    name = "SanctionsScreenAgent"
    tools = frozenset({"screen_sanctions"})

    def __init__(
        self,
        txn_path: str | Path = TXN_CSV,
        sanctions_path: str | Path = SANCTIONS_CSV,
        threshold: float | None = None,
    ) -> None:
        self.txn_path, self.sanctions_path = txn_path, sanctions_path
        self.threshold = resolve_threshold(threshold)

    def run(self, account_id: str, *, case_id: str, actor: str) -> Screening:
        with self.use_tool("screen_sanctions", case_id=case_id, actor=actor, threshold=self.threshold) as span:
            hits = [
                h
                for h in screen_counterparties(self.txn_path, self.sanctions_path, self.threshold)
                if h.account_id == account_id
            ]
            span.set_attribute("hit_count", len(hits))
        return Screening(account_id, self.threshold, hits, hits_to_findings(hits))
