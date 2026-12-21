# CLAUDE.md - Project Security Rules

These rules are strict and apply to all code, tests, logs, and commits in this repository.

## 1. PII and secrets
- Never log, print, or commit real PII (names, emails, phone numbers, government IDs, card numbers, patient records) or secrets (API keys, tokens, passwords).
- Use synthetic or masked data in `data/`, tests, and examples.
- Load secrets only from environment variables / `.env` via `python-dotenv`. `.env` must stay in `.gitignore`.
- Redact sensitive fields before any logging, error message, or LLM prompt.

## 2. LLM calls
- All LLM calls MUST go through `app/llm_router.py` (production stack: `backend/app/modules/ai_gateway/`). Never call `anthropic`, `httpx` to an LLM endpoint, or Ollama directly from other modules.
- Router policy (default): Claude (Anthropic) is the primary provider; Ollama / the self-hosted model is the fallback when Claude fails or is unavailable.
- Exception (ADR-008, proposed, not yet implemented): a customer install may set the self-hosted model as primary with no external model route. It is a per-install setting only, never per request, and guardrails, masking, grounding and audit stay identical. Do not add this switch outside ADR-008's design.
- Guardrails in `app/guardrails/` must run on inputs and outputs of every LLM call.

## 3. Testing and commits
- Run `pytest` before every commit; do not commit if tests fail.
- Add or update tests in `tests/` for every behavior change.
- Never bypass checks (e.g. `--no-verify`).

## Layout
- `app/` backend (FastAPI), `app/agents/` agents, `app/guardrails/` safety checks
- `data/` synthetic data (DuckDB), `tests/` pytest suite, `ui/` Streamlit UI
- `.claude/skills/`, `.claude/commands/` Claude Code extensions

## 0. Session start
- Read `docs/PROGRESS.md` first: it holds the current status, decisions, and the ordered next steps. Update it when you finish a step.

## 4. AML domain rules
- Mask all PANs, IBANs, SSNs and Aadhaar numbers before any prompt leaves the service.
- Never auto-file a SAR or freeze an account; every SAR draft keeps `requires_compliance_hitl = True` until a Compliance Officer approves it.
- Cite `txn_id` and timestamp for every anomaly; cite only IDs and amounts that exist in the ledger.
- MCP servers are pinned to exact versions in `.mcp.json` (`python -m app.guardrails.mcp_pins lint`).
- Live LLM tests (`pytest -m live`) are opt-in and run only during regression.
