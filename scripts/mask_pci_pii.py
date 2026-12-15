"""PreToolUse hook: block tool inputs that contain raw PAN/IBAN/Aadhaar/SSN/secrets (FR-04).

Stdlib-only path (no venv needed). Exit 2 blocks the call; any internal error also exits 2.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main() -> int:
    try:
        from app.hooks import pre_tool_use

        code, message = pre_tool_use(sys.stdin.read())
    except Exception as exc:  # fail closed, even if the import itself breaks
        code, message = 2, f"mask_pci_pii: hook failed closed ({type(exc).__name__}); tool call blocked"
    if message:
        print(message, file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
