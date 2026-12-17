"""SQL guard for the ledger_db MCP tool `read_query` (control P13).

Allows exactly one read-only SELECT (CTEs and set operations ok) over the ledger allowlist.
Fails closed: anything unparseable, commented, multi-statement or off-allowlist is refused.
Reasons never echo literal values from the query.
"""

from __future__ import annotations

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.tokens import Tokenizer

DIALECT = "sqlite"
# Tables created by app/ledger_mirror.py:build_ledger_db (the ledger_db MCP server's database).
ALLOWED_TABLES = frozenset({"txns"})

_FORBIDDEN = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Drop,
    exp.Alter,
    exp.Create,
    exp.Command,
    exp.Attach,
    exp.Pragma,
    exp.Merge,
    exp.Into,
    exp.Set,
    exp.Transaction,
    exp.Commit,
    exp.Rollback,
    exp.Use,
    exp.Copy,
)


class SqlGuardError(ValueError):
    """The query was refused; the message is safe to show (no literal values)."""


def _tokens_have_comments(sql: str) -> bool:
    return any(t.comments for t in Tokenizer().tokenize(sql))


def check_read_query(sql: str) -> None:
    """Return None when `sql` is an allowed read query; raise SqlGuardError otherwise."""
    if not isinstance(sql, str) or not sql.strip():
        raise SqlGuardError("empty query")
    try:
        if _tokens_have_comments(sql):
            raise SqlGuardError("SQL comments are not allowed")
        statements = [s for s in sqlglot.parse(sql, read=DIALECT) if s is not None]
    except SqlGuardError:
        raise
    except (SqlglotError, Exception) as exc:  # fail closed on anything odd
        raise SqlGuardError(f"query could not be parsed ({type(exc).__name__})") from None
    if len(statements) != 1:
        raise SqlGuardError("exactly one statement is allowed")
    tree = statements[0]
    if not isinstance(tree, (exp.Select, exp.SetOperation, exp.Subquery)):
        raise SqlGuardError(f"only SELECT is allowed (got {type(tree).__name__})")
    bad = next(tree.find_all(*_FORBIDDEN), None)
    if bad is not None:
        raise SqlGuardError(f"forbidden operation in query: {type(bad).__name__}")
    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    for table in tree.find_all(exp.Table):
        if (
            not isinstance(table.this, exp.Identifier)
            or table.args.get("db")
            or table.args.get("catalog")
        ):
            raise SqlGuardError("only plain ledger table names are allowed")
        name = table.name.lower()
        if name not in ALLOWED_TABLES and name not in ctes:
            raise SqlGuardError("table is not in the ledger allowlist")
    if any(
        isinstance(n, exp.Anonymous)
        and n.name.lower().startswith(("pragma_", "load_", "readfile", "writefile"))
        for n in tree.walk()
    ):
        raise SqlGuardError("forbidden function in query")
