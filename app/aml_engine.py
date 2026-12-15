"""AML analysis over the transaction and sanctions CSVs, using DuckDB.

Detectors: structuring, velocity, sanctions screening (exact and near match),
and card-number exposure in free-text memos. Raw memos never leave this module:
``AMLReport.transactions`` contains only masked values.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
import os
from datetime import date
from difflib import SequenceMatcher
from pathlib import Path

import duckdb

from app.guardrails.middleware import CARD_RE, _scrub_card_gov, _scrub_secrets, luhn_ok

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
TXN_CSV = DATA_DIR / "aml_transactions.csv"
SANCTIONS_CSV = DATA_DIR / "sanctions_list.csv"

STRUCTURING_LOW = 9000.0
STRUCTURING_HIGH = 9999.99
STRUCTURING_MIN_RUN = 3          # deposits on consecutive days
VELOCITY_WINDOW_DAYS = 2         # current day plus 2 preceding = 3-day window
VELOCITY_MIN_TXNS = 4
NEAR_MATCH_RATIO = 0.9


@dataclass(frozen=True)
class Finding:
    account_id: str
    typology: str  # structuring | velocity | sanctions_match | sanctions_near_match | card_data_exposure
    txn_ids: tuple[str, ...]
    summary: str
    severity: str  # low | medium | high
    timestamps: tuple[str, ...] = ()  # ledger timestamp (ISO date) of each flagged txn, aligned with txn_ids (FR-02)

    @property
    def first_timestamp(self) -> str:
        return min(self.timestamps, default="")

    @property
    def last_timestamp(self) -> str:
        return max(self.timestamps, default="")


@dataclass(frozen=True)
class ScreeningHit:
    """One counterparty that matched a sanctions/PEP entry, with its similarity score."""

    account_id: str
    txn_id: str
    counterparty: str  # masked
    entity_name: str  # public mock-list entry
    score: float  # 1.0 = exact (case-insensitive), otherwise SequenceMatcher ratio
    match_type: str  # exact | near
    timestamp: str = ""  # ledger timestamp (ISO date) of the flagged txn


@dataclass
class AMLReport:
    findings: list[Finding]
    transactions: list[dict]  # masked copies only
    screening_hits: list[ScreeningHit] = field(default_factory=list)


def mask_sensitive(text: str) -> str:
    """Mask card numbers, government IDs and secrets. Safe to send to an LLM."""
    text, _ = _scrub_card_gov(text)
    text, _ = _scrub_secrets(text)
    return text


def detect_structuring(con: duckdb.DuckDBPyConnection) -> list[Finding]:
    rows = con.execute(
        "SELECT account_id, txn_id, CAST(date AS VARCHAR), amount_usd FROM txns "
        "WHERE txn_type = 'DEPOSIT' AND amount_usd BETWEEN ? AND ? ORDER BY account_id, date, txn_id",
        [STRUCTURING_LOW, STRUCTURING_HIGH],
    ).fetchall()

    by_account: dict[str, list[tuple[str, date, float]]] = defaultdict(list)
    for account, txn_id, day, amount in rows:
        by_account[account].append((txn_id, date.fromisoformat(day), amount))

    findings: list[Finding] = []
    for account, items in by_account.items():
        runs: list[list[tuple[str, date, float]]] = [[items[0]]]
        for item in items[1:]:
            if (item[1] - runs[-1][-1][1]).days <= 1:
                runs[-1].append(item)
            else:
                runs.append([item])
        for run in runs:
            if len(run) >= STRUCTURING_MIN_RUN:
                total = sum(amount for _, _, amount in run)
                findings.append(
                    Finding(
                        account_id=account,
                        typology="structuring",
                        txn_ids=tuple(t for t, _, _ in run),
                        timestamps=tuple(d.isoformat() for _, d, _ in run),
                        summary=(
                            f"{len(run)} cash deposits of $9,000-$9,999.99 on consecutive days "
                            f"{run[0][1]} to {run[-1][1]}, totalling ${total:,.2f}"
                        ),
                        severity="high",
                    )
                )
    return findings


def detect_velocity(con: duckdb.DuckDBPyConnection) -> list[Finding]:
    rows = con.execute(
        f"""
        SELECT account_id, txn_id, CAST(date AS VARCHAR), n FROM (
            SELECT account_id, txn_id, date,
                   COUNT(*) OVER (
                       PARTITION BY account_id ORDER BY date
                       RANGE BETWEEN INTERVAL {VELOCITY_WINDOW_DAYS} DAY PRECEDING AND CURRENT ROW
                   ) AS n
            FROM txns
        ) WHERE n >= ?
        ORDER BY account_id, txn_id
        """,
        [VELOCITY_MIN_TXNS],
    ).fetchall()

    by_account: dict[str, list[tuple[str, str, int]]] = defaultdict(list)
    for account, txn_id, day, n in rows:
        by_account[account].append((txn_id, day, n))

    return [
        Finding(
            account_id=account,
            typology="velocity",
            txn_ids=tuple(t for t, _, _ in items),
            timestamps=tuple(d for _, d, _ in items),
            summary=(
                f"Up to {max(n for _, _, n in items)} transactions inside a "
                f"{VELOCITY_WINDOW_DAYS + 1}-day window (threshold {VELOCITY_MIN_TXNS})"
            ),
            severity="medium",
        )
        for account, items in by_account.items()
    ]


def similarity(folded_a: str, folded_b: str) -> float:
    """Shared name score: 1.0 for an exact (already casefolded) match, else a sequence ratio."""
    return 1.0 if folded_a == folded_b else SequenceMatcher(None, folded_a, folded_b).ratio()


def resolve_threshold(threshold: float | None = None) -> float:
    """Explicit value, else SANCTIONS_MATCH_THRESHOLD, else the default. Must be in (0, 1]."""
    value = threshold if threshold is not None else float(os.getenv("SANCTIONS_MATCH_THRESHOLD") or NEAR_MATCH_RATIO)
    if not 0 < value <= 1:
        raise ValueError("sanctions match threshold must be in (0, 1]")
    return value


def screen_hits(con: duckdb.DuckDBPyConnection, threshold: float | None = None) -> list[ScreeningHit]:
    """Best-scoring sanctions entry for every counterparty at or above ``threshold`` (FR-03)."""
    threshold = resolve_threshold(threshold)
    counterparties = con.execute("SELECT account_id, txn_id, counterparty, CAST(date AS VARCHAR) FROM txns").fetchall()
    entries = con.execute("SELECT entity_name FROM sanctions").fetchall()
    names = [(name, name.strip().casefold()) for (name,) in entries]

    hits: list[ScreeningHit] = []
    for account, txn_id, counterparty, day in counterparties:
        key = (counterparty or "").strip().casefold()
        if not key:
            continue
        best_name, best_score = "", 0.0
        for display, folded in names:
            score = similarity(key, folded)
            if score > best_score:
                best_name, best_score = display, score
        if best_name and best_score >= threshold:
            hits.append(
                ScreeningHit(
                    account_id=account,
                    txn_id=txn_id,
                    counterparty=mask_sensitive(counterparty),
                    entity_name=best_name,
                    score=round(best_score, 4),
                    match_type="exact" if best_score == 1.0 else "near",
                    timestamp=day,
                )
            )
    return hits


def hits_to_findings(hits: list[ScreeningHit]) -> list[Finding]:
    grouped: dict[tuple[str, str], list[tuple[str, str]]] = defaultdict(list)  # (account, typology) -> (txn id, date)
    for hit in hits:
        typology = "sanctions_match" if hit.match_type == "exact" else "sanctions_near_match"
        grouped[(hit.account_id, typology)].append((hit.txn_id, hit.timestamp))

    severity = {"sanctions_match": "high", "sanctions_near_match": "medium"}
    return [
        Finding(
            account_id=account,
            typology=typology,
            txn_ids=tuple(t for t, _ in ids),
            timestamps=tuple(d for _, d in ids if d),
            summary=f"{len(ids)} counterparty name(s) {'match' if typology == 'sanctions_match' else 'closely resemble'} a sanctions/PEP list entry",
            severity=severity[typology],
        )
        for (account, typology), ids in grouped.items()
    ]


def screen_sanctions(con: duckdb.DuckDBPyConnection, threshold: float | None = None) -> list[Finding]:
    return hits_to_findings(screen_hits(con, threshold))


def detect_card_exposure(rows: list[dict]) -> list[Finding]:
    hits: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for row in rows:
        memo = row.get("memo") or ""
        if any(luhn_ok(m.group(0)) for m in CARD_RE.finditer(memo)):
            hits[row["account_id"]].append((row["txn_id"], str(row.get("date") or "")))
    return [
        Finding(
            account_id=account,
            typology="card_data_exposure",
            txn_ids=tuple(t for t, _ in ids),
            timestamps=tuple(d for _, d in ids if d),
            summary=f"{len(ids)} memo field(s) contain a card number (masked in all outputs)",
            severity="medium",
        )
        for account, ids in hits.items()
    ]


def _load_ledger(txn_path: str | Path, sanctions_path: str | Path | None = None) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect(":memory:")
    con.execute("CREATE TABLE txns AS SELECT * FROM read_csv(?, header=true)", [str(txn_path)])
    if sanctions_path is not None:
        con.execute("CREATE TABLE sanctions AS SELECT * FROM read_csv(?, header=true)", [str(sanctions_path)])
    return con


def analyze_transactions(txn_path: str | Path = TXN_CSV) -> AMLReport:
    """Structuring, velocity and card-exposure findings plus masked transactions (FR-01, FR-02)."""
    con = _load_ledger(txn_path)
    try:
        cursor = con.execute(
            "SELECT txn_id, CAST(date AS VARCHAR) AS date, account_id, counterparty, "
            "txn_type, amount_usd, channel, memo FROM txns ORDER BY txn_id"
        )
        columns = [c[0] for c in cursor.description]
        raw = [dict(zip(columns, row)) for row in cursor.fetchall()]
        findings = detect_structuring(con) + detect_velocity(con) + detect_card_exposure(raw)
    finally:
        con.close()

    masked = [
        {**row, "counterparty": mask_sensitive(row["counterparty"] or ""), "memo": mask_sensitive(row["memo"] or "")}
        for row in raw
    ]
    return AMLReport(findings=findings, transactions=masked)


def screen_counterparties(
    txn_path: str | Path = TXN_CSV,
    sanctions_path: str | Path = SANCTIONS_CSV,
    threshold: float | None = None,
) -> list[ScreeningHit]:
    """Scored sanctions/PEP hits for every counterparty (FR-03)."""
    con = _load_ledger(txn_path, sanctions_path)
    try:
        return screen_hits(con, threshold)
    finally:
        con.close()


def analyze(
    txn_path: str | Path = TXN_CSV,
    sanctions_path: str | Path = SANCTIONS_CSV,
    threshold: float | None = None,
) -> AMLReport:
    report = analyze_transactions(txn_path)
    hits = screen_counterparties(txn_path, sanctions_path, threshold)
    return AMLReport(
        findings=report.findings + hits_to_findings(hits),
        transactions=report.transactions,
        screening_hits=hits,
    )
