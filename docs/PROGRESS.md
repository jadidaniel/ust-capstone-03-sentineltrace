# SentinelTrace progress and handoff

Read this first in a new session, then `docs/PRD.md` (requirements) and `CLAUDE.md` (rules).
Last updated: 2026-12-14 (release-gate pass: masking capture suite and eval gate done, uncommitted; offline suite 858 passed, 2 xfailed). Update the "Status", "Next steps" and "State of the repo" sections whenever you finish a step.

## React screens in `frontend/` (2026-12-17, uncommitted)
- **Built on the React + TypeScript shell:** Alerts (findings, filters, masked transactions, draft a SAR for one selected account), Screening, SAR drafts list, Case workspace (narrative, evidence, officer edit, approve, reject, record as filed, export, erase, audit trail, review record), KYC list and KYC record (officer clear or escalate with reason and confirmation). Ported from the Streamlit tabs in `ui/streamlit_app.py`.
- **Shared:** `src/api/types.ts` and `src/api/endpoints.ts` (hand-written, against `app/api.py`), `src/lib/format.ts`, `src/features/findings.ts`, `src/components/Notice.tsx`. `ApiError` now carries the API's own `detail` (the guardrail reason for a refused edit); its message still names the status only.
- **Tests:** 46 passing (`npx vitest run`); `npx tsc --noEmit`, `npx eslint . --max-warnings=0` and `npx vite build` pass. Screens are tested against a stubbed API (`src/test/mockApi.ts`), not a running backend.
- **Not done:** KYC new-customer screening form (with photo upload), draft-failure panel, the SAR editor placeholder route, Audit, Admin and Platform screens.
- **Demo sign-in (wired, not the target design):** the React app signs in with the existing `POST /auth/login`, keeps the bearer token in module memory only (a reload ends the session), and sends it as `Authorization: Bearer`. The Vite dev server proxies `/api/v1` to the API and strips the prefix. Checked live with the API running: login and the five read routes return 200 through the proxy, and a wrong password returns 401. Read routes only; no case was drafted, so no model call was made.
- **Still open (ADR-002, FR-SEC-01):** the target is a BFF with an HttpOnly session cookie and CSRF protection. Build it before any real use; the bearer token in memory is a demo compromise. Roles are demo-only: the API gives `officer` or `analyst` only, so the Admin, Auditor and Platform screens cannot be reached.

## Production revamp planning (2026-12-16, docs only)
- The production plan is in `docs/production/` (start with its `README.md`): `PRD_v2.md` (MVP-0 to MVP-3, FR-ING/DET/SCR/CASE/SAR/KYC/AI/SEC/AUD/RPT/ADM, NFRs, traceability to FR-01 to FR-14 and P01 to P24), `ARCHITECTURE.md` (C4 diagrams, modules, sequences, security, platform-neutral service map), `TECH_SPEC.md`, `TEST_STRATEGY.md`, `DEPLOYMENT.md`, `ROADMAP.md`, and six ADRs in `docs/production/adr/`.
- **Open decision:** the deployment platform (ADR-005) is not chosen; decide before MVP-1 staging. Other open items are in `PRD_v2.md` section 12.
- Chosen direction: React + TypeScript front end with the FastAPI backend as BFF (ADR-002); modular monolith (ADR-001); PostgreSQL system of record with DuckDB for analytics (ADR-003); Celery on Redis with an outbox, proposed (ADR-004); no government ID numbers, vendor attestation instead (ADR-006).
- No code changed in this step. `docs/PRD.md` v1.1 remains the capstone record.
- Next: confirm ADR-004 at the start of MVP-0; name the owner for ADR-005 and the sponsor's evaluation weights; then start MVP-0 sprint 1 (`ROADMAP.md`).
- **S0.1 (2026-12-17, done):** `backend/` skeleton: app factory, `/healthz` and `/readyz`, settings with `*_FILE` secrets, RFC 7807 errors, security headers, 11 module packages, 14 import contracts. CI gates G1 and G2 in `.github/workflows/gates.yml` (YAML parsed only; not run on GitHub yet).
- **S0.2 (2026-12-17, done):** guardrail registry and router ported into `backend/app/modules/ai_gateway/` (partial test port; live tests left out; lint waivers on ported files to remove in S0.3 cleanup). Persistence schema v1 with Alembic (15 tables; Postgres-only checks not run here). React shell in `frontend/` (Vite, React 18, TypeScript, MUI provisional).
- **S0.3 (2026-12-17, done except deploy and masking suite):** fail-closed audit writer with hash chain, audit events wired into SAR and case services (`AuditRecorder` protocol keeps the import contract); OpenTelemetry traces and metrics, JSON log allowlist and HTTP timing; Redis-backed per-user rate limiter (fail closed) and shared circuit breaker (router connects through its `breaker=` argument; default still in-process). Backend: 626 passed, 5 skipped (PostgreSQL-only).
- **Not done, blocked:** deploy to a non-prod cluster (ADR-005); masking capture suite on the ported pipeline (needs the SAR pipeline ported); Postgres runs (no Docker here); CI on GitHub; ADR-004 queue decision; identity provider for sign-in; the API layer that wires audit, rate limits and breaker to real routes.
- **Lint waivers to remove:** ported guardrail files carry file-level `# ruff: noqa` headers (see `backend/app/modules/ai_gateway/README.md`).

## State of the repo
- Integration work lives on feature branches; the shared remote is the team repo `jadidaniel/ust-capstone-03-sentineltrace`. Check `git branch -a` for the current state.
- History: baseline, Step 2 masking, Step 3 pipeline/schema/audit, Step 4 harness, guardrails P01-P19, then the peer's FastAPI service and KYC screening, and the review UI, red-team/eval tests, CI and pinned dependencies (`feature-ui-latest`). Use `git log` for exact commits.
- Step 4 (hooks, `.mcp.json`, skill, command, subagents, Docker files, CLI, ledger mirror) is committed.
- Git identity and credentials are personal: keep them out of this repo. Use your own global git config and credential manager.
- Offline tests: `python -m pytest` runs fully offline (live tests deselected). Always run it before committing (CLAUDE.md rule). CI runs the same on every PR.

## Rules of engagement (decided with the user)
- **Do not run live LLM tests** (`pytest -m live`) or make ad-hoc Claude calls during development; they cost proxy tokens. Run them only in the regression phase, when the user asks. `pytest.ini` excludes them by default.
- Claude is reached through the UST proxy: model `claude-sonnet-5-gama`, `ANTHROPIC_BASE_URL=https://llmproxy.ustrnd.com` (host only; the SDK appends `/v1/messages`), key in `.env` (gitignored; never print it).
- Fallback is Ollama `llama3.1:8b` (CPU only, ~100-120 s per SAR). Ollama has its own timeout (default 180 s, `OLLAMA_TIMEOUT_S`); Claude's is 30 s.
- All LLM calls go through `app/llm_router.py`. Guardrails run on the input and output of every model call. Orchestration is LangGraph. Synthetic data only.
- The data-handling rule forbids requesting, storing, processing or showing government ID numbers (Aadhaar, PAN, passport, SSN, licence). The KYC form takes document type, issuing country, expiry and KYC status only.
- Do not commit, push or delete GitHub repos unless the user asks.

## Status against the PRD
| Req | Status | Where |
| --- | --- | --- |
| FR-01 ledger features (DuckDB) | Done | `app/aml_engine.py` |
| FR-02 typology flags | Mostly: findings carry account, txn_ids, typology, severity; no per-flag timestamp field yet | `aml_engine.Finding` |
| FR-03 sanctions fuzzy match | Done (KYC name and address now also use NLP + regex, `app/kyc_nlp.py`: token order, initials, honorifics/suffixes, phonetic keys, street abbreviations, address components; matches carry `signals`): score + match type, configurable threshold (`SANCTIONS_MATCH_THRESHOLD`); shared `similarity()` helper | `aml_engine.screen_hits` |
| FR-04 masking (PAN Luhn, IBAN mod-97, Aadhaar Verhoeff, SSN) | Done incl. evasion probes and the pipeline-level capture suite (`tests/test_masking_pipeline.py`) | `app/guardrails/middleware.py`, `tests/test_masking.py` |
| FR-05 5Ws SAR, grounded | Done: all 5 parts, known txn_ids, ledger amounts only (+ the $10,000 CTR threshold); edits pass the same check | `app/sar_assistant.py`, `app/guardrails/groundedness.py`, `app/sar_schema.py` |
| FR-06 HITL, no filing without officer | Done: `requires_compliance_hitl` pinned true; `POST /cases/{id}/file` returns 403 unless a listed officer approved; filing is an internal record only (never sent to a regulator) | `app/api.py`, `sar_assistant.py`, `sar_schema.py`, `tests/test_api.py` |
| FR-07 Claude -> Ollama failover | Done. The router result carries `provider_label` (`ollama_fallback`); the raw `provider` field is still `ollama` | `app/llm_router.py` |
| FR-08 Streamlit review screen | Done: a client of the API (`ui/api_client.py`); SAR drafts with edit, approve, reject, file, export, erase; screening tab. Tested with AppTest through the real API; live drafting not run (costs tokens) | `ui/streamlit_app.py`, `app/sar_assistant.py` (`edit`, `_review_gate`), `tests/test_ui.py` |
| FR-09 audit span per tool/model call | Done: spans with case.id + actor.id; file or OTLP export; hooks emit spans; `sar.review`, `sar.file`, `case.erase`, `kyc.*` spans.; `otel-collector` service in compose (internal only, debug exporter; not yet run on a Docker host) | `app/audit.py`, `app/hooks.py`, `app/api.py` |
| FR-10 3-agent pipeline | Done (LangGraph: analyze -> screen -> draft; early exit when no findings) | `app/agents/` |
| FR-11 Customer onboarding (KYC) screening | Done: name with aliases, address and document each screened on their own; alias/alternate-identity note; masked mobile; officer clear/escalate; erase. In-memory store only | `app/kyc_screening.py`, `app/api.py` (`/onboarding/*`), `ui/streamlit_app.py` (KYC tab), `scripts/build_watchlist_data.py`, `tests/test_kyc.py` |
| FR-12 Image (face) screening | **CNN primary** (`app/kyc_cnn.py`: MTCNN + InceptionResnetV1 on PyTorch, cosine vs. reference embeddings; `IMAGE_ENGINE=cnn|llm|both`, default `cnn`; vision LLM is the optional second opinion). Tested with a fake embedder only: torch and weights are not installed here. Vision-LLM path below. Coded, off by default (`IMAGE_SCREENING_ENABLED=true`). Offline tests cover the parsing, the blocks sent and the failure paths with a fake router. **Not validated against a real model**; reference photos are colour placeholders, not faces | `app/kyc_image.py`, `app/llm_router.py` (`_ollama_message`), `tests/test_kyc.py` |
| FR-13 Guardrail status view | Done: `GET /guardrails` (authenticated; 24 controls, startup checks, assignment and rate-limit state, no secrets) API route only (the UI tab was removed on request: not needed by end users) | `app/api.py` |
| FR-14 Account assignment (P09) | Done: `ACCOUNT_ASSIGNMENTS_FILE`; analysts see and draft only for assigned accounts, 403 otherwise; officers see all; no file means all accounts (dev default) | `app/api.py`, `guardrails/l3_rag.py` |

Claude capabilities (PRD table): CLAUDE.md done; skills `aml-typology-check` + `sar-narrative-drafter` done; subagents `.claude/agents/*` done; `.mcp.json` pinned (lint passes) and **tool hashes pinned 2026-12-14** (16 filesystem tools, 6 SQLite tools); hooks wired in `.claude/settings.json` (MCP tools only); `/investigate-txn` done.

Guardrails: **one registry, PRD numbering.** `app/guardrails/prd_registry.py` holds the 24 controls P01-P24 (the PRD table). Each control runs its checks in order; controls with no per-request check name where they are enforced (`enforced_by`). The old C01-C24 registry is gone: its checks are now listed under the PRD id (e.g. C07/C08 are under P05). `tests/test_guardrails_24.py` checks the 24 ids, layer counts, run order and that each control is enforced somewhere. Request phase: 17 controls (P01-P17). Response phase: 7 (P18-P24).
- **Runs per request:** P02 limits, P03 model allowlist, P04 redaction, P05 injection, P06 topic, P07 harm, P09 document ACL and tenant (account check unwired), P10 spotlight, P12 OBO, P13 policy and tool allowlist, P14 HITL flag, P17 egress; response P18 DLP then masking, P19 link filter, P20 groundedness, P21 canary, P23 AI label, P24 audit.
- **Not run per request, by design:** P01 (the API's own bearer check in `app/api.py` enforces it; the `l1_gateway` copy stays unwired), P09 account check (assignment table empty, would deny all), P08 rule-pack lint, P11 memory and P22 schema helpers, P15 MCP scan, P16 container and P17 deploy checks (deployment tests).
- **Written but not invoked at runtime (gaps):** P02 circuit breaker (`l1_gateway.call_with_fallback` is not called by `llm_router`), P03 private-endpoint startup check (`assert_private_endpoints`) and ZDR header (`zdr_headers` not sent on Claude calls), P15 MCP startup scan (`assert_mcp_startup` not called at startup), P01 virtual keys. These need wiring; see Next steps.

## Frontend merge from `feature-ui-initial` (2026-12-13)
- **Ported (uncommitted):** `ui/theme.py`, `.streamlit/config.toml`, `tests/test_theme.py`; theme, brand, summary cards, status pills and readable headers applied to `ui/streamlit_app.py`; `Dockerfile` copies `.streamlit`. Offline suite: 567 pass.
- **Decided (2026-12-14):** the peer's FastAPI service (`app/api.py`) is the API. The earlier feature-branch contract, mock API, draft API and their contract tests were removed; the red-team/eval-gate tests were brought over and kept (`feature-ui-latest`). The single-view radio from the feature branch was dropped (the PRD requires tabs); the health pills were ported.
- Next: port the remaining UI polish, close FR-07 (surface `provider_label`), then the timing run.

## Remaining-tasks pass (2026-12-13, uncommitted)
- **Guardrails wired:** P02 circuit breaker in `llm_router` (`call_with_fallback`), `provider_label` (`claude` / `ollama_fallback`) next to the unchanged `provider`/`fallback_used`, ZDR header on Claude calls (header name `X-Zero-Data-Retention` is a placeholder: confirm with the provider), `app/guardrails/startup.py` `run_startup_checks()` (P03 private endpoints, P15 MCP scan) called from `create_app`. `STARTUP_GUARDS=warn` by default; `enforce` refuses to start while P15 hashes are unpinned. `OLLAMA_INTERNAL_HOSTS=ollama` is needed for the compose Ollama host.
- **FR-02:** findings carry `timestamps` (one per txn_id); `/findings` adds first/last. **Audit:** `GET /cases/{id}/audit` and an Audit trail section in the UI; events are in memory only (200 per case, 5000 cases) and are not removed by the erase route.
- **FR-09:** OTel collector service in `docker-compose.prod.yml` (`policies/otel-collector.yaml`, debug exporter only) and `opentelemetry-exporter-otlp-proto-http` pinned in `requirements.txt`. Not run: no Docker; confirm the image tag, the PyPI pin and that spans arrive with case id and actor.
- **Still open:** red-team suite and eval gate (a first attempt was blocked by the organisation's Zscaler AI Guard, nothing written; tests live on `feature-ui-initial`), MCP hash pinning, P01 virtual keys, P09 account check, persistence, model-string decision, Docker run, live ACC-9042 timing and failover runs.

## PRD v1.1 pass (2026-12-14)
Built from the peer plan (`docs/PLAN.md`) as three parallel workstreams, reviewed and merged on `feature-ui-latest`.
- **Guardrails (A):** `app/guardrails/review_text.py` `check_review_text` runs on every officer edit, right after the officer check and before grounding: length (P02), control characters and raw HTML (P22), injection and role spoofing (P05), output DLP that blocks and never masks (P18), external or untrusted links (P19). A violation becomes a 400 naming the control and the kind of problem, never the value. Registry notes updated for P02, P09, P14, P18, P19, P22. Known gap found: the L6 internal-IP pattern misses an address followed by a sentence-final dot; the edit check works around it, the L6 function itself is unchanged.
- **API (B):** per-user account assignment (`ACCOUNT_ASSIGNMENTS_FILE`, example in `data/account_assignments.example.json`; an unlisted analyst gets empty views and 403 on drafting, with an `access.denied` span); per-user route limit on `POST /cases` and `POST /onboarding/screen` (`API_RATE_LIMIT_PER_MIN`, default 10, returns 429 with `Retry-After`); security headers on every response including errors; `GET /guardrails`. Note: the limit counts before the assignment check, so a denied draft still uses one request.
- **UI (C):** page subtitle and header pills, an Analyst or Officer mode pill and a "How it works" list in the sidebar, an account filter, a "New investigation" box, a case progress stepper (Drafted, Officer review, Approved, Filed, or Rejected), approve, reject, export, record-as-filed and edit hidden in analyst mode, erase behind a confirmation checkbox, KYC pills per attribute, and a Guardrails tab. The UI still imports no backend code.
- **Tests:** 633 passed before, 685 passed and 2 xfailed after (the 2 are the known Member 1 gaps: the router `provider` label and the model-name allowlist). New files: `tests/test_review_text.py`, `tests/test_api_hardening.py`; `tests/test_ui.py` and `tests/test_theme.py` extended.
- **Settings:** `ACCOUNT_ASSIGNMENTS_FILE` (unset means all accounts visible) and `API_RATE_LIMIT_PER_MIN` (default 10).
- **Browser walk-through (2026-12-14, local, no live model):** Findings, Sanctions, SAR drafts (analyst mode, empty state), KYC with the synthetic alias and the Guardrails tab all render against the real API with no server or console errors. Not done: drafting, approve, edit, file and export in the browser, because they call the live model; run them in the regression phase. Cosmetic: the "Investigate and draft SAR" button label is clipped at narrow widths.

## KYC onboarding validation pass (2026-12-14)
- **Server (`app/kyc_screening.py`, `app/countries.py`, `app/api.py`):** Unicode names (NFKC, letters and `. ' -`, 2-100, no digits or repeats); any ID-, card- or IBAN-shaped value typed into name or address is refused without echoing it (reuses the middleware detectors); E.164 mobile with IN/GB/US rules; ISO 3166-1 country codes; document rules (`DOC_RULES`: PAN card and Aadhaar card are types only, no expiry, issued in IN; passport and licence need a future expiry; utility bill dated within 3 months); `id_verification` attestation (not_checked, verified_out_of_band, failed); photo quality checks on customer uploads only (size, aspect, blank, dark, bright, blur). 422 now returns every failing field as `{"field", "reason"}`; a `kyc.rejected` audit span carries field names and a count only. New `GET /onboarding/meta`.
- **UI:** meta-driven form with country selectboxes, a date picker, PAN card and Aadhaar card as document types, an ID verification choice, inline per-field errors from client pre-checks and from the server, and a photo preview. Falls back to the old plain fields if the meta route is unavailable.
- **Policy:** no ID number field was added, and nothing format-validates or stores an ID number (organisation rule). Real PAN or Aadhaar verification would need an exception from the administrators.
- **Tests:** 833 passed, 2 xfailed (the known router and model-name gaps).

## Release-gate pass (2026-12-14, uncommitted)
- **`tests/test_masking_pipeline.py` (new, 9 tests):** the 11 synthetic probes are planted in a ledger and captured at the full `InvestigationPipeline` (including a re-ask), at the HTTP body the real router sends to Ollama on failover, and across the API (responses, export, audit trail, spans, audit file). 0 leaks; failures name probe names only.
- **Bug found and fixed:** `POST /cases` echoed a card-shaped `account_id` in its 400 error and in the `access.denied` span. Added `safe_account_ref()` in `app/sar_assistant.py`; only ledger-shaped IDs (`ACC-<digits>`) are echoed now (NFR-03).
- **`tests/test_eval_gate.py` extended (+7 tests):** full-pipeline masking and draft checks, FR-01 acceptance, static compose checks, registry of 24 controls, and `GATE_MAP`, which fails if a PRD section 14 line is not mapped to tests that exist.
- PRD FR-04 and two section 14 boxes updated. Still open in section 14: the forced-failure and ACC-9042 timing live runs, and the Docker run.

## MCP pinning and UI polish (2026-12-14, uncommitted)
- **MCP hashes:** `policies/mcp_tool_hashes.json` now holds hashes for `aml_policies` (16 tools) and `ledger_db` (6 tools), taken from each server's `tools/list` and re-verified. `uv` was installed with `pip install --user uv` for this.
- **`ledger_db` launch fixed:** `mcp-server-sqlite@2025.4.25` does not pin its `mcp` dependency and crashed on `mcp` 2.x (`list_resources` missing), which is why the server failed to connect. `.mcp.json` now passes `--with=mcp<2` (the lint still passes). `data/aml_ledger.db` was rebuilt with `scripts/build_ledger_db.py` (git-ignored).
- **Finding:** `STARTUP_GUARDS=enforce` still refuses to start: P15 reports `not_scanned` because the API never launches the MCP servers, so it cannot compare descriptions. Pins exist; to run enforce mode, either scan the servers at startup or accept `not_scanned` as passing. Left as is, decision needed.
- **UI:** `st.tabs` kept (the PRD requires tabs; a single-view radio was tried and reverted); header pills for Claude and Ollama from the new `GET /health/providers` and `LLMRouter.status()` (no model call, 30 s cache in the UI); the primary button wraps instead of clipping.

## Next steps (suggested order)
1. ~~Run `pytest` and commit the work~~ **Done 2026-12-13**: offline `pytest` gives 552 passed, 3 deselected (554 after step 2). The work is committed (`d65a787`) and sits on `feat-sentineltrace-kyc-ui`.
2. Browser walk-through: **partly done 2026-12-14** (see the PRD v1.1 pass). Still to do: the drafting, officer edit, approve, file and export path with a real model, and image screening, both regression-phase items.
3. **Align the 24 controls with the PRD table**: **Done 2026-12-13 (registry only).** One registry in `prd_registry.py` with P01-P24; duplicate C-checks merged under PRD ids; 554 offline tests pass. Still open: wire the three gaps in the Status section (breaker into `llm_router`, the private-endpoint check and ZDR header on Claude calls, and the MCP startup scan), and decide on P09 (assignment source) and P01 virtual keys.
4. **Release gate**: `tests/test_eval_gate.py` (PRD acceptance list) + a red-team suite capturing real prompts through the pipeline and asserting 0 unmasked identifiers; groundedness test set; timing check for ACC-9042; onboarding red-team set (alias, address-only, near names, unrelated names).
5. **Persistence**: SAR cases and onboarding records are in memory only and are lost on restart. Decide on a store before any multi-user demo.
6. ~~Pin MCP tool hashes~~ **Done 2026-12-14.** Open: decide how P15 should pass in enforce mode (see the MCP pinning section).
7. Build and run the compose stack where Docker is running (it was not here): `docker compose -f docker-compose.prod.yml up -d --build`. Confirm non-root, no direct internet from `api` or `app`, Ollama model preloaded, `API_TOKEN_SECRET` and `COMPLIANCE_OFFICERS` set in `.env`.
8. Regression (only when asked): `pytest -m live` (Claude proxy, full pipeline on ACC-9042 under 3 min, forced Ollama fallback under 3 min), plus an image-screening run with real vision-capable models on the placeholder set.
9. Open PRD questions still to confirm with the team: `ollama_fallback` label, Aadhaar/SSN formats in mock data, connectors (assumed out of scope), whether to add an OTel collector, whether a React/Angular front end is required (currently post-MVP), and whether any government ID number matching is approved (currently excluded).

## NLP + CNN screening pass (2026-12-15, uncommitted)
- **Name/address:** `app/kyc_nlp.py` (new) layered on the old ratio in `screen_name` / `_address_score`; new deps `RapidFuzz`, `jellyfish` (pinned). A fuzzy score never exceeds 0.99, so only a casefold-equal name is "exact". A different house number, postcode, town or street type (road vs row) zeroes the address score.
- **Image:** `app/kyc_cnn.py` (new), wired in `app/api.py` (`create_app(face_embedder=...)` for tests). Setup: `pip install -r requirements-cnn.txt` (versions unverified), `python scripts/fetch_face_model.py` (downloads weights once from the facenet-pytorch release; run by hand), then `IMAGE_SCREENING_ENABLED=true`. Env: `IMAGE_ENGINE`, `FACE_MATCH_THRESHOLD` (default 0.70, uncalibrated), `FACE_MODEL_DIR`. A second-opinion flag was folded into `IMAGE_ENGINE=both`.
- **Caveat:** the watchlist photos are colour tiles with no faces, which was true when this was written; commit `21fb3c7` then replaced WL-001 to WL-003 with real face photos (the rest are still tiles, which MTCNN can return an embedding for, cosine -0.17 to a real face). Check that those photos are permitted under the synthetic-data rule in CLAUDE.md. Real-model run 2026-12-15 (torch 2.15.0 CPU, facenet-pytorch 2.6.0): same face 1.0, flipped+brighter 0.94, cropped 0.99, non-face image -> no face found; first call ~6 s to load, then ~0.2 s. Different-person pairs not tested (no face dataset here), so the 0.70 threshold is still uncalibrated. Face matching can be biased: triage only.
- **Tests:** `tests/test_kyc_nlp.py`, `tests/test_kyc_cnn.py`; suite 895 passed, 2 xfailed (the old reference-photo test was fixed: it assumed flat tiles).

## Known limits
- Groundedness proves IDs and amounts exist in the ledger, not that a sentence about T004 is true of T004.
- Masking skips numbers with invalid checksums and identifiers split across newlines or encoded (Base64/hex; that is guardrail #5).
- Hooks fail closed only via exit code 2; if `python` is missing from PATH a hook fails open.
- Ollama draft latency (~100-120 s) leaves a thin margin against the 3-minute target.
- Onboarding and SAR case stores are in memory. Erase removes the entry, but nothing persists to erase from disk.
- Watchlist photos are generated colour tiles. They test the image path only; they say nothing about face-matching accuracy. Vision-model face matching is unreliable and can be biased; it is a triage signal for a human.
- **Sign-in (2026-12-14):** `POST /auth/login` checks a user name and password against a SQLite database (`data/users.db`, created by `python scripts/make_demo_users.py`; PBKDF2 hashes; git-ignored). The API decides the role from `COMPLIANCE_OFFICERS`; the UI has no ID boxes, shows name and role, and has Sign out. Eight attempts a minute per user and source. `/auth/mock-token` remains for tests only. This is still a demo identity, not production SSO. Run the script once before starting the API, or nobody can sign in.
- The Guardrails tab was removed from the UI; `GET /guardrails` stays. UI restyled to a plain neutral look (one navy accent, no emoji, flat tables).
- The alias check only finds aliases the watchlist lists. It does not discover new ones.

## Quick commands
- Run locally (needs `API_TOKEN_SECRET` of 32+ chars, `COMPLIANCE_OFFICERS`, `MOCK_OIDC_ENABLED=true` in the environment): `python -m uvicorn app.api:create_app --factory --port 8000`, then `streamlit run ui/streamlit_app.py` with `API_BASE_URL=http://127.0.0.1:8000` (UI on http://localhost:8501).
- Optional image screening: add `IMAGE_SCREENING_ENABLED=true` (costs model tokens; regression only).
- Offline tests: `.venv\Scripts\python.exe -m pytest`
- Live regression (costs tokens): `.venv\Scripts\python.exe -m pytest -m live`
- Brief for one account: `python scripts/investigate_txn.py ACC-9042` (uses the live model)
- Rebuild the watchlist profiles and placeholder photos: `.venv\Scripts\python.exe scripts/build_watchlist_data.py`
- Pin lint: `python -m app.guardrails.mcp_pins lint`
- Rebuild masked ledger mirror: `.venv\Scripts\python.exe scripts/build_ledger_db.py`
- Pipeline diagram: `InvestigationPipeline().mermaid()`

## Guardrail resources, Phase 1 (branch feat-guardrail-resources)
- Done: sqlglot SQL guard on `read_query` (P13, `app/guardrails/sql_guard.py`, hook-wired); Llama Prompt Guard 2 classifier for P05 (`app/guardrails/prompt_guard.py`), a no-op until weights are fetched by hand (`scripts/fetch_guardrail_models.py`, needs `HF_TOKEN` and Meta's licence). `GET /guardrails` reports `prompt_guard` active or fallback. Suite: 1009 passed, 2 xfailed.
- Deferred: Presidio second PII detector (its subagent was blocked by the org content filter). Phase 2 cedarpy and Phase 3 red-team tools stay follow-ups; see `docs/GUARDRAIL_RESOURCES_PLAN.md`.
- Open: threshold 0.8 and the `LABEL_1` mapping are untested against real weights; `requirements-guardrails.txt` versions are unpinned.
