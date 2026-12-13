"""SQLite mirror of the ledger for the ledger_db MCP server (data/aml_ledger.db).

The mirror is built from the engine's *masked* transactions, so card numbers and other
identifiers never exist in the database an MCP tool can query. Same columns as the CSV.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from app.aml_engine import TXN_CSV, analyze_transactions

DEFAULT_DB = Path(__file__).resolve().parent.parent / "data" / "aml_ledger.db"
COLUMNS = ("txn_id", "date", "account_id", "counterparty", "txn_type", "amount_usd", "channel", "memo")


def build_ledger_db(db_path: str | Path = DEFAULT_DB, txn_path: str | Path = TXN_CSV) -> int:
    """(Re)create the mirror and return the number of rows written."""
    rows = analyze_transactions(txn_path).transactions
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    con = sqlite3.connect(path)
    try:
        con.execute(
            "CREATE TABLE txns (txn_id TEXT PRIMARY KEY, date TEXT, account_id TEXT, counterparty TEXT, "
            "txn_type TEXT, amount_usd REAL, channel TEXT, memo TEXT)"
        )
        con.executemany(
            f"INSERT INTO txns VALUES ({', '.join('?' * len(COLUMNS))})",
            [tuple(r[c] for c in COLUMNS) for r in rows],
        )
        con.commit()
    finally:
        con.close()
    return len(rows)
