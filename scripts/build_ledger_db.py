"""Build data/aml_ledger.db (masked mirror of the ledger) for the ledger_db MCP server."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.ledger_mirror import DEFAULT_DB, build_ledger_db  # noqa: E402

if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_DB
    print(f"wrote {build_ledger_db(target)} masked transactions to {target}")
