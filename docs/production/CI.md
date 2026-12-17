# CI gates G1 and G2

Status: sprint S0.1. Implemented in `.github/workflows/gates.yml`. The existing `.github/workflows/ci.yml` (root pytest suite, `tests` workflow) is unchanged.

The gates follow [TEST_STRATEGY.md](TEST_STRATEGY.md) section 10 and [DEPLOYMENT.md](DEPLOYMENT.md) section 3. Gates G3 to G5 are not implemented here.

## Behaviour when backend/ is absent

The `detect` job checks for `backend/pyproject.toml`, `backend/requirements*.txt` and `backend/Dockerfile`. A backend job whose input is missing is skipped with a notice (`::notice`) in the `detect` job. The gate stays green until the backend lands, and then starts enforcing with no workflow change.

## Gate table

| Gate | Trigger | Job (name in the Actions UI) | Tool | Fails the build when |
| --- | --- | --- | --- | --- |
| G1 lint and format | PR, main | `G1 lint and format (ruff)` | ruff check and ruff format --check on `backend/` | Any lint or format violation |
| G1 import boundaries | PR, main | `G1 import boundaries (import-linter)` | import-linter (`lint-imports`) | Any contract breach, for example a module importing a model SDK directly |
| G1 tests | PR, main | `G1 backend tests (pytest)` | pytest, `-m "not live"` | Any failing test. Live model tests are excluded (CLAUDE.md section 4). |
| G1 secrets | PR, main | `G1 secrets scan (gitleaks)` | gitleaks v8, default rules, full history | Any finding |
| G1 SAST | PR, main | `G1 SAST (Semgrep, default rules)` | Semgrep `--config auto`, `.semgrepignore` excludes `data/`, `logs/`, `docs/` | An ERROR (high) finding. On PRs, only findings new against the base commit. |
| G1 dependencies | PR, main | `G1 dependency audit (pip-audit)` | pip-audit `--strict` on each `backend/requirements*.txt` | Any known vulnerability, or unresolvable dependencies |
| G2 container | push to main only | `G2 container build, SBOM and image scan` | `docker build`, Syft (SPDX JSON, uploaded as an artefact), Trivy | A CRITICAL or HIGH finding that has a fix |

G2 runs after every G1 job. G2 is blocked if a G1 job fails or is cancelled.

## What is still a placeholder or not implemented

- **cosign signing:** a placeholder step with a notice. Not wired. It needs a registry (ADR-005 is open) and an `id-token: write` permission. No keys are stored in the repository.
- **SHA pinning:** actions use major tags (`@v4`, `@v5`, `@v0`). Trivy uses `@0.28.0`, since its action has no major tag. Full commit SHA pinning is a follow-up. Tool versions use ranges or image tags.
- **Gate contents not yet covered by G1:** contract tests, the guardrail offline set, masking probes, the 85% coverage check on core modules, and the traceability map check.
- **DAST (OWASP ZAP):** G3 and nightly. Not implemented.
- **Nightly red-team set and full scans:** not implemented. TEST_STRATEGY section 10 lists these as alerts, not blocking.
- **Dependency audit scope:** pip-audit reads `backend/requirements*.txt` only. The root `requirements*.txt` files, which the current root Dockerfile uses, are not audited until the backend lands.
- **Waivers:** there is no dated waiver file yet for pip-audit or Trivy, so any accepted finding currently blocks the build.
- **Unvalidated:** the workflows have not been run on GitHub. They run only after the branch is pushed.
