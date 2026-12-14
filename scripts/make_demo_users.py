"""Create data/users.db (SQLite): four synthetic demo accounts with hashed passwords.

    python scripts/make_demo_users.py                    # shared demo password printed once
    python scripts/make_demo_users.py --password "..."   # choose your own

The role is not written here. The API grants officer only to ids listed in COMPLIANCE_OFFICERS.
"""

import argparse
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.demo_users import DEFAULT_DB, DemoUsers  # noqa: E402

ACCOUNTS = [
    ("analyst-1", "Priya Raman"),
    ("analyst-2", "Daniel Okafor"),
    ("officer-1", "Mei Tanaka"),
    ("officer-2", "Lucas Ferreira"),
]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--password", default=None)
    parser.add_argument("--out", default=str(DEFAULT_DB))
    args = parser.parse_args()
    password = args.password or secrets.token_urlsafe(9)
    DemoUsers.seed(args.out, ACCOUNTS, password)
    print(f"Wrote {len(ACCOUNTS)} demo users to {args.out}")
    if not args.password:
        print(f"Demo password (shared by all four, shown once): {password}")


if __name__ == "__main__":
    main()
