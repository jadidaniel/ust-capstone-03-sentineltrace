"""The import-linter contracts ([tool.importlinter] in pyproject.toml) hold on the tree.

They also catch violations. Violations are introduced only in a temporary copy of the
package, never in the committed tree.
"""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def _lint_imports_command() -> str:
    # importlinter.cli has no __main__ guard, so the console script is the entry point.
    found = shutil.which("lint-imports", path=str(Path(sys.executable).parent))
    if found is None:
        pytest.fail("lint-imports is not installed in this environment (pip install -e '.[dev]')")
    return found


def _run_lint_imports(cwd: Path) -> subprocess.CompletedProcess[str]:
    # Fixed argv, no shell; the executable comes from this interpreter's bin directory.
    return subprocess.run(  # noqa: S603
        [_lint_imports_command()],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )


def test_import_contracts_pass_on_committed_tree() -> None:
    result = _run_lint_imports(BACKEND_ROOT)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "0 broken" in result.stdout


@pytest.mark.parametrize(
    ("relative_path", "source", "expected_contract"),
    [
        pytest.param(
            "app/modules/identity/service/bad_cross_module.py",
            "import app.modules.ingestion.repository\n",
            "Cross-module: identity",
            id="cross-module-repository",
        ),
        pytest.param(
            "app/modules/identity/api/bad_layer.py",
            "import app.modules.identity.repository\n",
            "Layer rule: api must not import repository",
            id="api-imports-repository",
        ),
        pytest.param(
            "app/modules/identity/service/bad_service.py",
            "import app.modules.identity.api\n",
            "Layer rule: service must not import api",
            id="service-imports-api",
        ),
    ],
)
def test_import_contracts_detect_violation_in_temporary_copy(
    tmp_path: Path, relative_path: str, source: str, expected_contract: str
) -> None:
    shutil.copytree(
        BACKEND_ROOT / "app",
        tmp_path / "app",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    shutil.copy2(BACKEND_ROOT / "pyproject.toml", tmp_path / "pyproject.toml")
    violation = tmp_path / relative_path
    violation.write_text(source, encoding="utf-8")

    result = _run_lint_imports(tmp_path)

    assert result.returncode != 0, result.stdout
    assert "BROKEN" in result.stdout
    assert expected_contract in result.stdout
