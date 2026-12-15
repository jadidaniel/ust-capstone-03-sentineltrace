"""TxnAnalyzerAgent: ledger features and typology flags for one account (FR-01, FR-02)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app.agents.base import Agent
from app.aml_engine import TXN_CSV, Finding, analyze_transactions


@dataclass
class TxnAnalysis:
    account_id: str
    findings: list[Finding]  # structuring, velocity, card_data_exposure
    transactions: list[dict]  # masked copies for this account only


class TxnAnalyzerAgent(Agent):
    name = "TxnAnalyzerAgent"
    tools = frozenset({"analyze_ledger"})

    def __init__(self, txn_path: str | Path = TXN_CSV) -> None:
        self.txn_path = txn_path

    def run(self, account_id: str, *, case_id: str, actor: str) -> TxnAnalysis:
        with self.use_tool("analyze_ledger", case_id=case_id, actor=actor) as span:
            report = analyze_transactions(self.txn_path)
            findings = [f for f in report.findings if f.account_id == account_id]
            span.set_attribute("finding_count", len(findings))
        transactions = [t for t in report.transactions if t["account_id"] == account_id]
        return TxnAnalysis(account_id, findings, transactions)
