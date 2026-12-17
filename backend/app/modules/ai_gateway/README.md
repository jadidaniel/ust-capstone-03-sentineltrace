# ai_gateway module (S0.2 guardrail port)

This module holds the guardrail controls P01 to P24 and the model router, ported from the
prototype (`app/guardrails/`, `app/llm_router.py`) under the layout in `docs/production/TECH_SPEC.md`
section 2 and `docs/production/ARCHITECTURE.md` section 7.5.

## What is ported

| Prototype | Backend location |
| --- | --- |
| `app/guardrails/prd_registry.py` | `guardrails/prd_registry.py` (control list unchanged) |
| `app/guardrails/middleware.py` | `guardrails/middleware.py` |
| `app/guardrails/l1_gateway.py` | `guardrails/l1_gateway.py` |
| `app/guardrails/l2_input.py`, `prompt_guard.py` | `guardrails/l2_input.py`, `guardrails/prompt_guard.py` |
| `app/guardrails/l3_rag.py`, `sql_guard.py` | `guardrails/l3_rag.py`, `guardrails/sql_guard.py` |
| `app/guardrails/l4_tool.py`, `mcp_pins.py` | `guardrails/l4_tool.py`, `guardrails/mcp_pins.py` |
| `app/guardrails/l6_output.py`, `groundedness.py`, `review_text.py` | `guardrails/l6_output.py`, `guardrails/groundedness.py`, `guardrails/review_text.py` |
| `app/guardrails/startup.py` | `guardrails/startup.py` |
| `app/llm_router.py` | `router.py` (`LLMRouter`) |
| `app/sar_schema.py` | `app/modules/sar/schemas/sar_schema.py` |
| `app/core` path arithmetic | `app/core/paths.py` (`repo_root()`, override with `POLICY_ROOT`) |

Check logic is unchanged. Imports point at the new package paths. Policy and deploy files are read
through `repo_root()` (`policies/`, `.mcp.json`, `Dockerfile`, `docker-compose.prod.yml`).

## Where each control runs

The registry (`guardrails/prd_registry.py`) is the single list. Request controls run before the
provider call and response controls run after it.

| Control | Phase | Enforcement point |
| --- | --- | --- |
| P01 OIDC bearer | request | Enforced by the API auth layer (not a per-request check here) |
| P02 rate, budget, size, tool cap, breaker | request | `middleware.py` checks; breaker in `l1_gateway.py`, called by `router.py` |
| P03 private endpoints, ZDR, model allowlist | request | `middleware.py` allowlist; endpoint check in `startup.py` |
| P04 PII and secret redaction | request | `middleware.py` |
| P05 injection classifier | request | `l2_input.py`, `prompt_guard.py` |
| P06 topic rail, P07 harmful content | request | `l2_input.py` |
| P08 rule-pack lint | deploy | `policies/rbi_pci_rule_pack.json` lint test |
| P09 permission-aware retrieval | request | `middleware.py` ACL and tenant checks; `l3_rag.py` helpers |
| P10 spotlighting and sanitiser | request | `middleware.py`, `l3_rag.py` |
| P11 memory validation and erasure | request/API | `l3_rag.py` memory helpers |
| P12 OBO per tool call | request | `middleware.py`, `l4_tool.py` |
| P13 policy as code | request | `middleware.py`, `l4_tool.py` (`policies/tool_policy.json`) |
| P14 HITL | request | `middleware.py` (`requires_compliance_hitl`) |
| P15 MCP pinning | startup | `mcp_pins.py`, `l4_tool.py`, `startup.py` |
| P16, P17 container and egress | deploy | Deploy files, tested through the registry pointers below |
| P18 output DLP | response | `l6_output.py`, `middleware.py`; officer edits via `review_text.py` |
| P19 link and image filter | response | `l6_output.py`; officer edits via `review_text.py` |
| P20 groundedness | response | `groundedness.py`, `middleware.py` |
| P21 canary | response | `middleware.py` |
| P22 schema and encoding | response | `l6_output.py` with `sar/schemas/sar_schema.py` |
| P23 AI label | response | `middleware.py` |
| P24 audit | response | `middleware.py` (fail closed) |

## Tests

Ported tests live in `backend/tests/guardrails/` and `backend/tests/ai_gateway/`:

- `test_registry.py` (from `test_guardrails_24`)
- `test_guardrails_l1.py`, `test_guardrails_l2.py`, `test_guardrails_l4.py`, `test_guardrails_l5.py`,
  `test_guardrails_l6.py`, `test_guardrails_wiring.py`, `test_prompt_guard.py`, `test_sql_guard.py`
- `test_guardrails_l3.py`: partial (see below)
- `test_masking.py`: partial (see below)
- `test_review_text.py`: unit tests only
- `ai_gateway/test_llm_router.py`, `ai_gateway/test_startup_and_breaker.py`

### Partial ports

- `test_guardrails_l3.py`: the three DuckDB ledger tests were removed
  (`test_cross_account_query_returns_no_rows`, `test_filter_keeps_only_assigned_rows`,
  `test_unknown_user_sees_no_rows`). They need `data/aml_transactions.csv` and the prototype ledger
  path. The P09 assignment and check tests remain.
- `test_masking.py`: keeps the `_scrub_card_gov` tests and the tests that do not use
  `mask_sensitive`. Removed: the `app.aml_engine` import and
  `test_mixed_identifiers_in_one_prompt_leave_nothing_raw` (it calls `mask_sensitive`).
- `test_review_text.py`: the API-level cases were removed (they need `app.api` and `app.agents`).

### Skipped files (not ported)

- `test_redteam.py`: imports `app.api`, `app.sar_assistant`.
- `test_masking_pipeline.py`: imports `app.aml_engine` and the prototype pipeline.
- `test_eval_gate.py`: imports `app.api`, `app.sar_assistant`.

### Live tests left out

- `test_llm_router_live.py` and `test_pipeline_live.py` (`pytest -m live`). Live tests are not
  ported, and no deselect option was added. They can be ported later as an opt-in regression suite.

## Lint waivers (temporary)

Ruff runs with the backend rules in `pyproject.toml` (annotations, line length, pytest style). The
prototype code does not meet them. Each ported file starts with a file-level
`# ruff: noqa: <codes>` header that lists the rules it does not meet (ANN, E501, PT018, PT006, PT011,
N818, SIM105, C408, RUF005, RUF001 and similar). Two S-code false positives are waived per line with
a reason: `S105` on the env-var name `OIDC_HMAC_SECRET` in `l1_gateway.py`, and `S608` on the
constant table name in `l3_rag.py`.

These waivers are temporary. The ported prototype code is a reference to be refactored, not a
finished module. Remove each waiver when that file is rewritten to the backend standard. The cleanup
is the S0.3 follow-up. Do not add new waivers to new code.

## Prototype paths still named by the registry

`prd_registry.py` keeps the `enforced_by` text unchanged. These entries name prototype paths that
do not exist in the backend. They are a handoff record, not runtime behaviour. The registry test
checks that each control has checks or an `enforced_by` entry. It does not check that the file
exists.

- `app/api.py` (P01 `current_user`, P09 erase routes, P11 erase routes)
- `app/sar_assistant.py` (P14 `SARAssistant._review_gate`)
- `tests/test_startup_and_breaker.py` (P02 breaker)
- `tests/test_guardrails_l2.py` (P08 rule-pack lint)
- `tests/test_deploy_config.py` (P16, P17)
- `docs/PROGRESS.md` (status references in the registry docstring)

The `policies/` and `.mcp.json` files are still at the repository root and are read through
`repo_root()`.
