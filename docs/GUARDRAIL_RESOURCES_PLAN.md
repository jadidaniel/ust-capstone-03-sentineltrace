# Plan: add free guardrail tools (Phase 1)

Status: **planned, not implemented.** Written 2026-12-16. Source list: `UST_AI_Guardrails_Resources_and_Downloads.md` (course resources).

## Context
SentinelTrace has 24 in-house guardrail controls (`app/guardrails/prd_registry.py`, P01-P24). Of the free tools on the course list it uses only LangGraph, OpenTelemetry and Pydantic (none of them guardrails). The goal is to harden three controls with free, self-hosted tools without removing any existing check:

- a SQL guard (P13 tool guard),
- a second PII detector (P04 input redaction, P18 output DLP),
- a prompt-injection classifier (P05).

Decisions made with the user:
- **Phase 1 only.** Cedar (Phase 2) and the red-team tools (Phase 3) are follow-ups.
- If a new model-based check (Presidio, Prompt Guard 2) is missing or fails to load, **fall back to the existing checks**: warn, and never be weaker than today.

Ground rules (CLAUDE.md, PROGRESS.md): existing checks stay as the fail-safe and keep their probe suites; no customer data leaves the service (so no managed cloud services); LLM calls stay in `app/llm_router.py`; synthetic data only; tests run offline with fakes (nothing downloads at runtime or in CI); run offline `pytest` before any commit; no live LLM tests.

## 1. sqlglot SQL guard (P13): smallest, no model
- Applies to the `ledger_db` MCP tool `read_query` (Claude Code agents, through the PreToolUse hook). The API never runs model-written SQL.
- New `app/guardrails/sql_guard.py`: `check_read_query(sql)` using `sqlglot.parse` (SQLite dialect). Allow exactly one `SELECT`. Reject multiple statements, `INSERT/UPDATE/DELETE/DROP/ALTER/CREATE/ATTACH/PRAGMA/VACUUM`, comments that hide a second statement, and tables outside the ledger allowlist. Unparseable SQL is refused (fail closed).
- Wire into `pre_tool_use` in `app/hooks.py` for tool names ending in `read_query`, before the masking check. Exit code 2 with a reason that never echoes values. The hook stays fail-closed on any exception.
- Tests: `tests/test_sql_guard.py` (plain SELECT and joins pass; stacked statements, writes, `PRAGMA`, `ATTACH`, comment tricks and non-ledger tables are blocked); extend `tests/test_hooks.py`.

## 2. Presidio as a second PII detector (P04, P18)
- New `app/guardrails/presidio_check.py`: lazy-load `AnalyzerEngine` with the small spaCy model, plus custom recognizers for PAN, IBAN, Aadhaar and SSN validated with the existing `aadhaar_ok`, `iban_ok`, `luhn_ok` helpers in `app/guardrails/middleware.py`.
- Analyze-only `detect(text)`; `mask_with_presidio(text)` merges its spans with `_scrub_card_gov` output, so anything either detector finds is masked. Log entity types and counts only, never values.
- Fallback: if `presidio-analyzer` or the spaCy model is missing, only the regex path runs (today's behaviour) and the startup status says so.
- Wire into `c05_pii_email_phone`, `c06_pii_card_gov_id`, `c20_output_dlp` (`middleware.py`) and `review_text.py` (officer edits block and never mask).
- Tests: `tests/test_presidio_check.py` (real model skipped when absent, fake-detector tests for the merge and fallback); rerun `tests/test_masking.py` and `tests/test_masking_pipeline.py` (11 probes, 0 leaks must hold).

## 3. Llama Prompt Guard 2 (22M) for injection (P05)
- New `app/guardrails/prompt_guard.py`: lazy `transformers` classifier on CPU from `PROMPT_GUARD_DIR` (default `models/prompt-guard-2-22m`); threshold `PROMPT_GUARD_THRESHOLD` (default 0.8, uncalibrated; tune on `tests/redteam_probes.py`).
- Add inside `check_p05_injection` (`app/guardrails/l2_input.py`): block when the regex rules fire **or** the score is at or above the threshold. It runs on the text from `candidate_texts()`, so decoded base64 and hex payloads are scored too.
- Fallback: model missing or unloadable means regex rules only, with a startup warning.
- `scripts/fetch_guardrail_models.py` (new, run by hand): downloads the gated weights using `HF_TOKEN` from the environment (never printed or stored). The user must first accept Meta's licence on the model page. `models/` is already git-ignored.
- Tests: `tests/test_prompt_guard.py` with an injected fake classifier (above and below threshold, unavailable model falls back, decoded payloads scored); extend `tests/test_redteam.py`.

## 4. Packaging, docs, status
- `requirements-guardrails.txt` (new, optional, like `requirements-cnn.txt`): `presidio-analyzer`, the spaCy model, `transformers`, `torch`. `sqlglot` goes in the main `requirements.txt` (no model). Pin exact versions after they install together.
- `GET /guardrails` and the startup checks (`app/api.py`, `app/guardrails/startup.py`) report each new tool as `active` or `fallback`; update the P04, P05, P13, P18 notes in `prd_registry.py`.
- Update `docs/PRD.md` (guardrail table) and `docs/PROGRESS.md` (status, new env vars `PROMPT_GUARD_DIR`, `PROMPT_GUARD_THRESHOLD`).

## Follow-ups (not in Phase 1)
- **Phase 2:** cedarpy policy to replace the hard-coded account and role rules (`AccountAssignments` in `app/guardrails/l3_rag.py`, `policies/tool_policy.json`) for P09, P12, P13.
- **Phase 3, regression phase only (costs tokens):** garak, PyRIT or Promptfoo against the running API; optional Llama Guard 3 (1B) for P07 and P18.
- **Skipped on purpose:** NeMo Guardrails, Guardrails AI, LLM Guard (overlap, heavy); Instructor (wraps the Anthropic client directly and would break the `llm_router` rule); managed cloud services (data would leave the service).

## Critical files
- Modify: `app/hooks.py`, `app/guardrails/l2_input.py`, `app/guardrails/middleware.py`, `app/guardrails/review_text.py`, `app/guardrails/startup.py`, `app/guardrails/prd_registry.py`, `app/api.py`, `requirements.txt`, `docs/PRD.md`, `docs/PROGRESS.md`
- New: `app/guardrails/sql_guard.py`, `presidio_check.py`, `prompt_guard.py`, `scripts/fetch_guardrail_models.py`, `requirements-guardrails.txt`, `tests/test_sql_guard.py`, `test_presidio_check.py`, `test_prompt_guard.py`
- Reuse: `_scrub_card_gov`, `aadhaar_ok`, `iban_ok`, `luhn_ok`, `mask_value`, `candidate_texts`, `_matches_any`, `tests/redteam_probes.py`, the lazy-model pattern in `app/kyc_cnn.py`

## Verification
1. With the optional tools **not** installed, the offline suite stays green (`.venv\Scripts\python.exe -m pytest`): proves the fallback.
2. Install `requirements-guardrails.txt`, run `scripts/fetch_guardrail_models.py` (needs `HF_TOKEN` and the accepted licence), rerun `pytest`: the Presidio and Prompt Guard tests run for real and the masking probes still show 0 leaks.
3. Hook check: `pre_tool_use` allows a plain `SELECT` and blocks `SELECT 1; DROP TABLE txns` (exit 2).
4. `GET /guardrails` shows each new tool as `active` or `fallback`.
5. Compare red-team results before and after to choose the Prompt Guard threshold. Do not run `pytest -m live`.
