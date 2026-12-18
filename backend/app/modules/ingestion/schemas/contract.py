"""The versioned schema contract for ledger transactions (FR-ING-01).

Version 1 matches the synthetic ledger file ``data/aml_transactions.csv``. A change to a field,
a type or a limit is a new version. Rule codes are fixed identifiers so a report can name the
rule without ever carrying a value (NFR-07).
"""

import re
from typing import Final

SCHEMA_VERSION: Final[str] = "1"

# Required columns in the file contract, in the order the prototype ledger uses.
COLUMNS: Final[tuple[str, ...]] = (
    "txn_id",
    "date",
    "account_id",
    "counterparty",
    "txn_type",
    "amount_usd",
    "channel",
    "memo",
)
CURRENCY: Final[str] = "USD"

TXN_TYPES: Final[frozenset[str]] = frozenset(
    {
        "ACH_IN",
        "ACH_OUT",
        "CARD_PURCHASE",
        "DEPOSIT",
        "TRANSFER",
        "WIRE_IN",
        "WIRE_OUT",
        "WITHDRAWAL",
    }
)
CHANNELS: Final[frozenset[str]] = frozenset({"ACH", "ATM", "BRANCH", "ONLINE", "POS", "WIRE"})

TXN_ID_RE: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9_-]{1,64}")
# Synthetic ledger account reference. At most 10 digits, so it can never be an ID-shaped value.
LEDGER_ACCOUNT_RE: Final[re.Pattern[str]] = re.compile(r"ACC-\d{1,10}")

MAX_COUNTERPARTY: Final[int] = 200
MAX_MEMO: Final[int] = 500
MAX_AMOUNT_MINOR: Final[int] = 10**13  # 100 billion, in minor units
MAX_FILE_BYTES: Final[int] = 10 * 1024 * 1024
MAX_FILE_ROWS: Final[int] = 100_000
MAX_QUARANTINE_ROWS_KEPT: Final[int] = 10_000

# File-level rule codes (the whole file is rejected).
FILE_EMPTY: Final[str] = "empty_file"
FILE_TOO_LARGE: Final[str] = "file_too_large"
FILE_TOO_MANY_ROWS: Final[str] = "too_many_rows"
FILE_UNREADABLE: Final[str] = "unreadable_file"
FILE_MISSING_COLUMN: Final[str] = "missing_column"
FILE_UNEXPECTED_COLUMN: Final[str] = "unexpected_column"
FILE_DUPLICATE_COLUMN: Final[str] = "duplicate_column"
FILE_UNSUPPORTED_FORMAT: Final[str] = "unsupported_format"

# Row-level rule codes (the row is quarantined, the rest of the file loads).
ROW_WRONG_COLUMN_COUNT: Final[str] = "wrong_column_count"
ROW_MISSING_VALUE: Final[str] = "missing_value"
ROW_INVALID_TXN_ID: Final[str] = "invalid_txn_id"
ROW_INVALID_TIMESTAMP: Final[str] = "invalid_timestamp"
ROW_INVALID_ACCOUNT: Final[str] = "invalid_account_id"
ROW_INVALID_AMOUNT: Final[str] = "invalid_amount"
ROW_INVALID_TXN_TYPE: Final[str] = "invalid_txn_type"
ROW_INVALID_CHANNEL: Final[str] = "invalid_channel"
ROW_FIELD_TOO_LONG: Final[str] = "field_too_long"
ROW_UNSAFE_LEADING: Final[str] = "unsafe_leading_character"
ROW_IDENTIFIER_SHAPED: Final[str] = "identifier_shaped_value"
ROW_TOKENIZATION_UNAVAILABLE: Final[str] = "tokenization_unavailable"
ROW_CONTROL_CHARACTER: Final[str] = "control_character"
ROW_CONFLICTING_DUPLICATE: Final[str] = "conflicting_duplicate"
