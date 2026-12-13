# CLAUDE.md - Project Security Rules

These rules are strict and apply to all code, tests, logs, and commits in this repository.

## 1. PII and secrets
- Never log, print, or commit real PII (names, emails, phone numbers, government IDs, card numbers, patient records) or secrets (API keys, tokens, passwords).
- Use synthetic or masked data in `data/`, tests, and examples.
- Load secrets only from environment variables / `.env` via `python-dotenv`. `.env` must stay in `.gitignore`.
- Redact sensitive fields before any logging, error message, or LLM prompt.

## 2. LLM calls
- All LLM calls MUST go through `app/llm_router.py`. Never call `anthropic`, `httpx` to an LLM endpoint, or Ollama directly from other modules.
- Router policy: Claude (Anthropic) is the primary provider; Ollama is the fallback when Claude fails or is unavailable.
- Guardrails in `app/guardrails/` must run on inputs and outputs of every LLM call.

## 3. Testing and commits
- Run `pytest` before every commit; do not commit if tests fail.
- Add or update tests in `tests/` for every behavior change.
- Never bypass checks (e.g. `--no-verify`).

## Layout
- `app/` backend (FastAPI), `app/agents/` agents, `app/guardrails/` safety checks
- `data/` synthetic data (DuckDB), `tests/` pytest suite, `ui/` Streamlit UI
- `.claude/skills/`, `.claude/commands/` Claude Code extensions
