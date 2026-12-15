"""PostToolUse hook: write the OTel audit span for a tool call and flag unmasked output.

Needs opentelemetry, which lives in the project venv, so it re-runs itself there when started
with another interpreter. Exit 2 reports a problem to Claude; any internal error also exits 2.
"""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _venv_python() -> Path:
    return ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def main() -> int:
    stdin_text = sys.stdin.read()
    try:
        venv = _venv_python()
        in_venv = Path(sys.prefix).resolve() == (ROOT / ".venv").resolve()
        if venv.exists() and not in_venv and not os.environ.get("SENTINEL_HOOK_REEXEC"):
            env = {**os.environ, "SENTINEL_HOOK_REEXEC": "1"}
            done = subprocess.run([str(venv), str(Path(__file__).resolve())], input=stdin_text, text=True, env=env)
            return done.returncode
        from app.hooks import post_tool_use

        code, message = post_tool_use(stdin_text)
    except Exception as exc:
        code, message = 2, f"audit_tool_call: hook failed closed ({type(exc).__name__})"
    if message:
        print(message, file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
