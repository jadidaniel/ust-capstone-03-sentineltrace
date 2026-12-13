# SentinelTrace progress and handoff

Read this first in a new session, then `docs/PRD.md` (requirements) and `CLAUDE.md` (rules).
Last updated: 2026-12-11. Update the "Status", "Next steps" and "State of the repo" sections whenever you finish a step.

## State of the repo
- Branch `feat-baseline_ust`. Remotes: `origin` = fork `nagaust/ust-capstone-03-sentineltrace`; `upstream` = original `jadidaniel/ust-capstone-03-sentineltrace`.
- Commits (newest first): `118f204` Step 3 pipeline/schema/audit, `203343e` Step 2 masking, `6d48018` baseline. Pushed to origin and upstream: baseline only. Steps 2 and 3 are local commits (not pushed).
- **Step 4 is built but NOT committed** (hooks, `.mcp.json`, skill, command, subagents, Docker files, CLI, ledger mirror, tests, this file). Run `pytest`, then commit.
- Git identity: Nagarajan C <nagarajancnair@gmail.com> (global config). Pushing to `upstream` worked only with the `nagarajancnair-ust` GitHub credentials: `git -c credential.https://github.com.username=nagarajancnair-ust push upstream <branch>`.
- Offline tests: `.venv\Scripts\python.exe -m pytest` -> 205 pass (3 live tests deselected). Always run this before committing (CLAUDE.md rule).

## Rules of engagement (decided with the user)
- **Do not run live LLM tests** (`pytest -m live`) or make ad-hoc Claude calls during development; they cost proxy tokens. Run them only in the regression phase, when the user asks. `pytest.ini` excludes them by default.
- Claude is reached through the UST proxy: model `claude-sonnet-5-gama`, `ANTHROPIC_BASE_URL=https://llmproxy.ustrnd.com` (host only; the SDK appends `/v1/messages`), key in `.env` (gitignored; never print it).
- Fallback is Ollama `llama3.1:8b` (CPU only, ~100-120 s per SAR). Ollama has its own timeout (default 180 s, `OLLAMA_TIMEOUT_S`); Claude's is 30 s.
- All LLM calls go through `app/llm_router.py`. Orchestration is LangGraph. Synthetic data only.
- Do not commit, push or delete GitHub repos unless the user asks.

## Status against the PRD
| Req | Status | Where |
| --- | --- | --- |
| FR-01 ledger features (DuckDB) | Done | `app/aml_engine.py` |
| FR-02 typology flags | Mostly: findings carry account, txn_ids, typology, severity; no per-flag timestamp field yet | `aml_engine.Finding` |
| FR-03 sanctions fuzzy match | Done: score + match type, configurable threshold (`SANCTIONS_MATCH_THRESHOLD`) | `aml_engine.screen_hits` |
| FR-04 masking (PAN Luhn, IBAN mod-97, Aadhaar Verhoeff, SSN) | Done incl. evasion probes. Pipeline-level "0 unmasked in captured prompts" suite still to write | `app/guardrails/middleware.py`, `tests/test_masking.py` |
| FR-05 5Ws SAR, grounded | Done: all 5 parts, known txn_ids, ledger amounts only (+ the $10,000 CTR threshold) | `app/sar_assistant.py`, `app/guardrails/groundedness.py`, `app/sar_schema.py` |
| FR-06 HITL, no filing without officer | Partial: `requires_compliance_hitl` pinned true in schema; export blocked until approval; analyst cannot self-approve. **No HTTP filing endpoint returning 403 yet** | `sar_assistant.py`, `sar_schema.py` |
| FR-07 Claude -> Ollama failover | Done. Label is `provider="ollama"` + `fallback_used`, PRD says `ollama_fallback`: decide | `app/llm_router.py` |
| FR-08 Streamlit review screen | Baseline UI exists (uses `SARAssistant` directly). Not yet moved onto the pipeline; approve/edit/reject audit spans not wired | `ui/streamlit_app.py` |
| FR-09 audit span per tool/model call | Done: spans with case.id + actor.id; file or OTLP export; hooks emit spans. No OTel collector service in compose | `app/audit.py`, `app/hooks.py` |
| FR-10 3-agent pipeline | Done (LangGraph: analyze -> screen -> draft; early exit when no findings) | `app/agents/` |

Claude capabilities (PRD table): CLAUDE.md done; skills `aml-typology-check` + `sar-narrative-drafter` done; subagents `.claude/agents/*` done; `.mcp.json` pinned (lint passes) but **tool-description hashes not yet pinned**; hooks wired in `.claude/settings.json` (MCP tools only); `/investigate-txn` done.

Guardrails: the 24-control registry exists in `middleware.py` but its numbering/meaning **differs from the PRD table** (e.g. code C01 = request size, PRD #1 = OIDC). Not yet aligned. Missing vs PRD: OIDC + virtual keys (#1), ZDR header (#3), ReBAC per assigned account (#9), erase route (#11), OPA/Cedar policy incl. freeze gate (#13), Docker egress/non-root verified at runtime (#16, #17), SIEM/go-live gate test (#24).

## Next steps (suggested order)
1. Commit Step 4 (run `pytest` first).
2. **Align the 24 controls with the PRD table**: renumber/re-spec `middleware.py` and `tests/test_guardrails_24.py`; add the missing controls above (OIDC token check + scoped key, ReBAC, erase route, policy-as-code freeze/write gate, ZDR config test).
3. **FR-06 endpoint**: FastAPI app (`app/api.py`) with draft, approve/reject, and `file` returning 403 without officer approval; OBO token per tool call (#12).
4. **Release gate**: `tests/test_eval_gate.py` (PRD acceptance list) + a red-team suite capturing real prompts through the pipeline and asserting 0 unmasked identifiers; groundedness test set; timing check for ACC-9042.
5. Move the Streamlit UI onto `InvestigationPipeline` with approve/edit/reject actions audited (FR-08).
6. Pin MCP tool hashes: run each MCP server once, export `tools/list` JSON, then `python -m app.guardrails.mcp_pins pin <server> <tools.json>`. Needs `uv` (`pip install uv`) for the SQLite server; on native Windows `npx` may need a `cmd /c` wrapper.
7. Build and run the compose stack where Docker is running (it was not here): `docker compose -f docker-compose.prod.yml up -d --build`; confirm non-root, no direct internet from `app`, Ollama model preloaded.
8. Regression: run `pytest -m live` (Claude proxy, full pipeline on ACC-9042 under 3 min, forced Ollama fallback under 3 min).
9. Open PRD questions still to confirm with the team: `ollama_fallback` label, Aadhaar/SSN formats in mock data, connectors (assumed out of scope), whether to add an OTel collector.

## Known limits
- Groundedness proves IDs and amounts exist in the ledger, not that a sentence about T004 is true of T004.
- Masking skips numbers with invalid checksums and identifiers split across newlines or encoded (Base64/hex; that is guardrail #5).
- Hooks fail closed only via exit code 2; if `python` is missing from PATH a hook fails open.
- Ollama draft latency (~100-120 s) leaves a thin margin against the 3-minute target.

## Quick commands
- Offline tests: `.venv\Scripts\python.exe -m pytest`
- Live regression (costs tokens): `.venv\Scripts\python.exe -m pytest -m live`
- Brief for one account: `python scripts/investigate_txn.py ACC-9042` (uses the live model)
- Pin lint: `python -m app.guardrails.mcp_pins lint`
- Rebuild masked ledger mirror: `.venv\Scripts\python.exe scripts/build_ledger_db.py`
- Pipeline diagram: `InvestigationPipeline().mermaid()`
