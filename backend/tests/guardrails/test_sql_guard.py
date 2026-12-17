# ruff: noqa: ANN001, ANN201  (prototype style; see README)
"""SQL guard for ledger_db read_query (control P13)."""

import pytest

from app.modules.ai_gateway.guardrails.sql_guard import SqlGuardError, check_read_query

OK = [
    "SELECT txn_id FROM txns WHERE account_id = 'ACC-9042'",
    "select count(*), sum(amount_usd) from txns group by account_id",
    "SELECT a.txn_id, b.txn_id FROM txns a JOIN txns b ON a.counterparty = b.counterparty",
    "WITH big AS (SELECT * FROM txns WHERE amount_usd > 9000) SELECT * FROM big",
    "SELECT txn_id FROM txns UNION SELECT txn_id FROM txns",
    "SELECT 1 FROM txns WHERE memo = 'a -- b'",
    "SELECT 1;",
]
BAD = [
    "SELECT 1 FROM txns; DROP TABLE txns",
    "SELECT 1 FROM txns; SELECT 2 FROM txns",
    "INSERT INTO txns VALUES (1)",
    "UPDATE txns SET amount_usd = 0",
    "DELETE FROM txns",
    "DROP TABLE txns",
    "ALTER TABLE txns ADD COLUMN x TEXT",
    "CREATE TABLE t AS SELECT * FROM txns",
    "ATTACH DATABASE 'x.db' AS x",
    "PRAGMA table_info(txns)",
    "VACUUM",
    "SELECT 1 FROM txns -- ; DROP TABLE txns",
    "SELECT 1 FROM txns /* x */; DROP TABLE txns",
    "SELECT 1 /* hidden */ FROM txns",
    "SELECT * FROM sqlite_master",
    "SELECT * FROM users",
    "SELECT * FROM txns JOIN sanctions ON 1=1",
    "SELECT * FROM main.txns",
    "SELECT * FROM pragma_table_info('txns')",
    "SELECT * INTO t FROM txns",
    "SELEC FROM ((",
    "",
    "   ",
]


@pytest.mark.parametrize("sql", OK)
def test_allowed(sql):
    assert check_read_query(sql) is None


@pytest.mark.parametrize("sql", BAD)
def test_blocked(sql):
    with pytest.raises(SqlGuardError):
        check_read_query(sql)


def test_non_string_blocked():
    with pytest.raises(SqlGuardError):
        check_read_query(None)


def test_reason_does_not_echo_literals():
    with pytest.raises(SqlGuardError) as e:
        check_read_query("SELECT * FROM secret_tbl WHERE x = 'TOPSECRETVALUE'")
    assert "TOPSECRETVALUE" not in str(e.value)
