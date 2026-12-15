"""Launcher for /investigate-txn: runs ``python -m app.cli investigate`` inside the project venv."""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")

if __name__ == "__main__":
    interpreter = str(VENV_PY) if VENV_PY.exists() else sys.executable
    sys.exit(subprocess.run([interpreter, "-m", "app.cli", "investigate", *sys.argv[1:]], cwd=ROOT).returncode)
