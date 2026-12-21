# SentinelTrace Production Technical Specification

Version 2.1 · 2026-12-18 (triage, closure notes, alert intake, outcome metrics, network, jurisdiction profiles, model mode) · Companion to `PRD_v2.md` 2.2 and `ARCHITECTURE.md` 2.1.

Written for: developers building the production system.

## 1. Stack

| Layer | Choice | Version floor | Notes |
| --- | --- | --- | --- |
| Backend language | Python | 3.13 | Same as the prototype |
| API framework | FastAPI | current 0.x | OpenAPI is the contract |
| Validation | Pydantic v2 | 2.x | Also drives settings |
| ORM and migrations | SQLAlchemy 2, Alembic | 2.x | Expand and contract migrations |
| Database | PostgreSQL | 16 | Row-level security per tenant |
| Queue | Celery on Redis (ADR-004, accepted) | 5.x | Postgres outbox |
| Triage model | Gradient-boosted trees (proposed: LightGBM or XGBoost) with per-feature contributions for reason codes | current | Library chosen in S1.3; pinned; runs on CPU |
| Synthetic data | Seeded generator in `backend/tools/synthdata/` (proposed: Faker for synthetic names and addresses, numpy for transaction flows) | current | No real identifiers |
| Cache, limits, breaker | Redis | 7 | |
| Analytics | DuckDB over Parquet | current | Batch only |
| Orchestration of agents | LangGraph | current | Kept from prototype |
| Tracing | OpenTelemetry SDK, OTLP exporter | 1.x | |
| Frontend | React 18, TypeScript 5, Vite | current | |
| Frontend data | TanStack Query, TanStack Router | current | |
| UI kit | MUI or shadcn/ui (decided in MVP-0) | current | Accessibility tested with axe |
| API client | Generated from OpenAPI | n/a | No hand-written fetch wrappers |
| Container base | Distroless or slim Python, non-root | n/a | Read-only root filesystem |

## 2. Repository layout

```
backend/
  app/
    main.py                 # app factory: routers, middleware, startup checks
    core/                   # settings, db session, errors, logging, tracing, security headers
    modules/
      identity/  ingestion/  detection/  triage/  network/  screening/
      cases/  sar/  kyc/  ai_gateway/  audit/  admin/  reporting/
        api/  service/  repository/  models/  schemas/
    workers/                # job entry points, retry policy
  tools/
    synthdata/              # seeded synthetic data generator (FR-OUT-04)
    triage_train/           # offline training and validation pack for the triage model
  migrations/               # Alembic
  tests/
    unit/  integration/  contract/  guardrails/  redteam/  eval/
frontend/
  src/
    api/                    # generated client
    features/               # alerts, cases, sar, closure, screening, kyc, network, metrics, admin, audit
    components/
    routes/
  tests/
deploy/
  helm/sentineltrace/       # chart (see DEPLOYMENT.md)
  policies/                 # egress allowlist, rule packs, tool hashes, jurisdiction profiles
  compose/                  # single-node Compose variant of the release package (NFR-15)
docs/
```

Migration mapping from the prototype (the `app/` tree of the capstone):

| Prototype file | Production location | Change |
| --- | --- | --- |
| `app/aml_engine.py` | `modules/detection/service/` and `modules/screening/service/` | Split by responsibility; the pure functions stay |
| `app/kyc_nlp.py` | `modules/screening/service/matching/` | Unchanged logic |
| `app/kyc_screening.py` | `modules/kyc/service/` | Repository layer for persistence |
| `app/kyc_cnn.py`, `kyc_image.py` | `modules/kyc/service/image/` | Calibrated threshold; config from admin module |
| `app/sar_assistant.py` | `modules/sar/service/` and `modules/cases/service/` | State moves to the database; the review gate stays |
| `app/sar_schema.py` | `modules/sar/schemas/` | Unchanged |
| `app/agents/` | `modules/sar/agents/` | LangGraph nodes run in workers |
| `app/llm_router.py` | `modules/ai_gateway/router.py` | Redis breaker; Claude and fallback adapters |
| `app/guardrails/` | `modules/ai_gateway/guardrails/` | Registry kept; checks unchanged; tests kept |
| `app/audit.py`, `app/hooks.py` | `modules/audit/` | Hash chain added; hooks become middleware |
| `app/api.py` | Split across `modules/*/api/` | One router per module |
| `app/demo_users.py`, mock token | Removed in production | OIDC in `modules/identity/` |
| `ui/streamlit_app.py` | Retired after parity | React screens in `frontend/src/features/` |
| `ui/theme.py` | Design tokens for the React theme | Colours and spacing carried over |

## 3. API conventions

- **Base path:** `/api/v1`. Breaking changes need a new version.
- **Content type:** JSON, UTF-8. Dates in RFC 3339 UTC.
- **Identifiers:** UUIDv7 for new records; the ledger's `ACC-<digits>` and `txn_id` values are kept as external identifiers.
- **Pagination:** cursor-based (`cursor`, `limit` up to 200), with `next_cursor` in the response.
- **Idempotency:** `POST` routes that create work accept `Idempotency-Key`. Keys are kept for 24 hours and the original response is returned on a repeat.
- **Concurrency:** resources that users edit carry an `ETag`. Writes send `If-Match`; a stale write returns `412`.
- **Long-running work:** `202 Accepted` with a `Location` header for the job. Job resources report `queued`, `running`, `succeeded` or `failed`, with a progress field.
- **Errors:** RFC 7807 problem details. A problem names the field and the rule, never the value (NFR-07). Example shape:

```json
{
  "type": "https://sentineltrace.local/problems/validation",
  "title": "Validation failed",
  "status": 422,
  "errors": [{"field": "customer.name", "reason": "identifier_shaped_value"}]
}
```

- **Security headers** on every response: `Content-Security-Policy`, `Strict-Transport-Security`, `X-Content-Type-Options: nosniff`, `Cache-Control: no-store` for restricted data, `Referrer-Policy: no-referrer`, and frame denial.

### 3.1 Key endpoints

| Method and path | Purpose | Role | MVP |
| --- | --- | --- | --- |
| `GET /auth/login`, `GET /auth/callback`, `POST /auth/logout`, `GET /auth/session` | OIDC flow and session | any | 0 |
| `POST /ingestion/batches` | Register a batch file in the object store and start ingestion | Admin, Platform | 1 |
| `GET /ingestion/batches/{id}` | Batch status and quarantine counts | Admin | 1 |
| `POST /events/transactions` | REST event push (idempotent) | Integration client | 1 |
| `POST /ingestion/alert-batches` | Register an external alert file for a mapped source | Admin, Integration client | 1 |
| `POST /events/alerts` | REST push of external alerts (idempotent) | Integration client | 1 |
| `GET/POST /admin/alert-sources` | Alert source mappings (four-eyes activation) | Admin | 1 |
| `GET /alerts` | Alert queue sorted by triage score (filters, cursor) | Analyst+ (assigned) | 1 |
| `GET /alerts/{id}` | Alert with findings, masked transactions, score and reason codes | Analyst+ (assigned) | 1 |
| `GET /cases/{id}/entity` | Entity 360 summary, each item linked to its source | Analyst+ (assigned) | 1 |
| `POST /cases/{id}/closure-notes` | Start closure-note drafting job (202) | Analyst+ (assigned) | 1 |
| `POST /cases/{id}/closure` | Close with reason code and the final note version | Analyst+ (assigned) | 1 |
| `GET /qa/samples`, `POST /qa/samples/{id}/result` | QA sampling queue and outcome | QA Reviewer | 1 |
| `GET/POST /admin/triage-models`, `POST /admin/triage-models/{id}/approve` | Triage model versions and approval | Admin; Model Risk Validator approves | 1 |
| `GET /metrics/outcomes?group=copilot\|baseline` | Outcome metrics and pilot comparison; CSV export | Senior Investigator, Compliance Officer, Admin | 1 |
| `GET/POST /admin/jurisdiction-profiles`, `POST .../{id}/activate` | Jurisdiction profiles (four-eyes) | Admin, Compliance | 1 |
| `GET /cases/{id}/network` | Bounded subgraph with evidence txn_ids, ReBAC-filtered | Analyst+ (assigned) | N |
| `POST /cases` | Open case from alert | Analyst+ (assigned) | 1 |
| `POST /cases/{id}/assignment` | Assign or reassign | Senior Investigator | 1 |
| `POST /cases/{id}/transitions` | State change (validated) | Analyst+ | 1 |
| `POST /cases/{id}/sar-drafts` | Start drafting job (202) | Analyst+ (assigned) | 1 |
| `GET /sar-drafts/{id}` | Draft with current version and HITL flag | Analyst+ (assigned) | 1 |
| `POST /sar-drafts/{id}/versions` | Edit (`If-Match`); edits pass output guardrails | Analyst+ (assigned) | 1 |
| `POST /sar-drafts/{id}/approvals` | Approve or reject (four-eyes) | Compliance Officer | 1 |
| `POST /sar-drafts/{id}/filing-records` | Internal filing record | Compliance Officer | 1 |
| `GET /sar-drafts/{id}/export?format=pdf\|json` | Export with AI label | Analyst+ (assigned); officers | 1 |
| `POST /screening/checks` | Screen a party | Analyst+ | 1 |
| `POST /screening/hits/{id}/dispositions` | Disposition a hit (four-eyes for true match) | Analyst+ | 1 |
| `POST /kyc/applications` | Onboarding intake (no ID fields). Already built at `/api/v1/kyc/applications` | Analyst+ | 2 |
| `POST /kyc/applications/{id}/attestations` | Vendor attestation webhook (signed) | Vendor | 2 |
| `POST /kyc/applications/{id}/decisions` | Clear or escalate | Compliance Officer | 2 |
| `GET /audit/events` | Search audit (case, actor, date) | Auditor | 1 |
| `GET /audit/verify` | Chain verification result | Auditor, Platform | 1 |
| `GET/POST /admin/rules`, `POST /admin/rules/{id}/activate` | Rule versions; activation needs second approver | Admin, Compliance | 1 |
| `GET /platform/guardrails` | Control status, startup checks (no prompt text, no secrets) | Platform Operator | 0 |
| `GET /healthz`, `GET /readyz` | Liveness and readiness (no auth, no data) | Platform | 0 |

## 4. Domain model

```mermaid
erDiagram
  TENANT ||--o{ USER : has
  TENANT ||--o{ ACCOUNT : owns
  ACCOUNT ||--o{ TRANSACTION : records
  RULE_VERSION ||--o{ ALERT : produces
  ACCOUNT ||--o{ ALERT : raises
  ALERT ||--o{ FINDING : contains
  ALERT ||--o| CASE : opens
  CASE ||--o{ SAR_DRAFT : has
  SAR_DRAFT ||--o{ SAR_VERSION : versions
  SAR_DRAFT ||--o{ APPROVAL : receives
  CASE ||--o{ COMMENT : has
  CASE ||--o{ ATTACHMENT : has
  LIST_VERSION ||--o{ SCREENING_HIT : cites
  CASE ||--o{ SCREENING_HIT : relates
  SCREENING_HIT ||--o{ DISPOSITION : receives
  KYC_APPLICATION ||--o{ KYC_CHECK : runs
  KYC_APPLICATION ||--o| RISK_RATING : has
  KYC_APPLICATION ||--o{ ATTESTATION : records
  TENANT ||--o{ AUDIT_EVENT : chains
  ALERT_SOURCE ||--o{ ALERT : maps
  TRIAGE_MODEL_VERSION ||--o{ ALERT_SCORE : produces
  ALERT ||--o| ALERT_SCORE : has
  CASE ||--o{ CLOSURE_NOTE : has
  CASE ||--o| QA_SAMPLE : sampled
  JURISDICTION_PROFILE ||--o{ TENANT : configures
  ACCOUNT ||--o{ EDGE : links
```

Key constraints:
- `SAR_DRAFT.requires_compliance_hitl` is a boolean column with a check constraint `= true`. No update statement can change it.
- `APPROVAL` has `approver_id <> author_id` as a check.
- `FINDING` stores `rule_version_id` and `batch_id`.
- `AUDIT_EVENT` stores `prev_hash` and `hash`. The table is append-only: `UPDATE` and `DELETE` are revoked from the application role; erasure removes restricted content from linked rows and keeps IDs and hashes.
- `ATTESTATION` holds the status, vendor reference and date only. There is no column for an identity document number.
- `ALERT` stores `source_id`, the external alert reference and the mapping version; `(source_id, external_ref)` is unique.
- `ALERT_SCORE` stores score, reason codes (codes and template IDs, no free text) and `triage_model_version_id`. There is no column or job that turns a score into a closure.
- `TRIAGE_MODEL_VERSION` stores the artefact digest, feature list, training data reference, validation report reference, approver and status; `approver_id <> created_by` is a check.
- `CLOSURE_NOTE` reuses the SAR versioning, grounding and AI label rules (same version table design with `purpose = closure_note`).
- `EDGE` stores tenant, from and to account tokens, txn_id, amount, timestamp and batch ID.

## 5. Jobs and workers

| Queue | Job | Concurrency | Retry | Idempotency |
| --- | --- | --- | --- | --- |
| `ingestion` | Batch load and quarantine | 2 per tenant | 3, exponential | Batch ID and row hash |
| `detection` | Feature build and rule run per batch | 2 per tenant | 3 | Batch ID plus rule version |
| `screening` | Screen a party; re-screen on list change | 8 | 3 | Party hash plus list version |
| `drafting` | SAR draft or closure note | per-provider limit (Claude: 8; self-hosted: 2, sized per install) | 2 (then fallback) | Job ID |
| `triage` | Score new or changed alerts | 4 per tenant | 3 | Alert ID plus model version |
| `network` | Incremental graph build and network rules per batch | 1 per tenant | 3 | Batch ID plus rule version |
| `reporting` | Dashboard refresh, export packages | 1 | 3 | Report ID |
| `retention` | Retention and erasure execution | 1 | 5 | Record ID |

Job state is stored in PostgreSQL, not only in the queue. A worker that dies mid-job leaves the job in `running`; a reaper moves it back to `queued` after a lease expires. Outbox rows are relayed in order per aggregate.

## 6. AI gateway contract

The gateway is the only code path to a model. Callers pass a `ModelRequest` and receive a `ModelResult`. Nothing else imports a model SDK (import-linter rule).

```
ModelRequest:
  tenant_id, actor_id, case_id       # for budgets and audit
  purpose                            # e.g. sar_draft, closure_note, sar_edit_check, kyc_image_triage
  prompt_id, prompt_version          # from prompt registry
  messages                           # already masked and spotlighted by the caller
  obo_token                          # short-lived, audience = gateway

ModelResult:
  text, provider, provider_label     # claude | fallback | self_hosted
  model_mode                         # claude | self_hosted (install setting, ADR-008)
  fallback_reason                    # timeout | rate_limited | server_error | breaker_open | none
  model_id, prompt_version
  guardrail_decisions                # control id, decision, count (no text)
  requires_compliance_hitl           # always true for SAR purposes
  ai_label                           # text label to show with the output
```

Rules:
- Request guardrails P02 to P17 run before the provider call. Response guardrails P18 to P24 run after it. Both run on every call, including fallback calls and edit checks.
- A failing guardrail returns a typed error with the control ID. The error never contains the input text.
- Budget check happens before the call. An over-budget request returns `429` with `Retry-After`.
- The provider adapters are the only code that reads provider credentials.
- In `self_hosted` mode the Claude adapter is not constructed, so no credential or route exists for it; startup fails if `CLAUDE_*` settings are present in that mode.
- Triage scoring and network rules never call the gateway.

## 7. Authorization model

- **Roles** (`Analyst`, `Senior Investigator`, `Compliance Officer`, `QA Reviewer`, `Model Risk Validator`, `Admin`, `Auditor`, `Platform Operator`) come from IdP groups through a configuration mapping.
- **Assignments** (`assignment(user_id, account_id | team_id, valid_from, valid_to)`) drive ReBAC. Query builders add the assignment filter; the service layer also checks the single record it returns.
- **Policy function:** `authorize(actor, action, resource) -> Decision` with the role x action x scope matrix. Deny is the default. Every denial writes an `access.denied` audit event with the action and resource ID (no field values).
- **Four-eyes** is checked in the service, and the database constraint backs it up.

## 8. Frontend specification

### 8.1 Screens

| Route | Screen | Roles | MVP |
| --- | --- | --- | --- |
| `/login` | Sign-in redirect and error page | all | 0 |
| `/alerts` | Alert queue sorted by triage score, reason codes, filters and SLA states | Analyst+ | 1 |
| `/cases/:id` | Case workspace: entity 360, findings, masked transactions, screening, comments, state stepper, close with reason | Analyst+ | 1 |
| `/cases/:id/closure/:noteId` | Closure-note editor (same behaviour as the SAR editor) | Analyst+ | 1 |
| `/qa` | QA sample queue and checklist | QA Reviewer | 1 |
| `/metrics` | Outcome dashboard and pilot comparison | Senior Investigator, Officer, Admin | 1 |
| `/cases/:id/network` | Network view | Analyst+ | N |
| `/cases/:id/sar/:draftId` | SAR editor: sections, citations, versions, approval actions | Analyst+ (edit); Officer (approve) | 1 |
| `/screening` | Screening queue and hit disposition | Analyst+ | 1 |
| `/kyc` and `/kyc/:id` | Onboarding intake, attribute results, decision | Analyst+; Officer | 2 |
| `/audit` | Audit search and case trail | Auditor | 1 |
| `/admin` | Rules, lists, retention, users, flags, alert sources, jurisdiction profiles, triage model versions | Admin (Model Risk approves models) | 1 |
| `/platform` | Guardrail status and job metrics | Platform Operator | 0 |

### 8.2 Behaviour

- **Role-aware rendering:** the server decides what a user may do; the UI hides actions it knows are not allowed. The UI is never the only check.
- **Model text** is rendered as plain text. There is no `dangerouslySetInnerHTML` in the codebase (lint rule). Citations (txn IDs) are detected by a parser and shown as links to the transaction row.
- **Editor:** saves a version on blur or on a button; shows the diff against the last saved version; shows the groundedness result per sentence after each save.
- **Errors:** field-level errors from the problem details; a generic message otherwise.
- **Accessibility:** WCAG 2.1 AA; keyboard operation for every action; focus management on dialogs; colour is never the only signal (status also uses text).
- **Reason codes:** shown as short plain sentences next to the score, never as the only signal for a decision; the score is labelled "priority, not a decision".
- **Amounts:** formatted by the active jurisdiction profile (INR lakh and crore grouping for India).
- **Performance budget:** first contentful paint under 2 s on the reference laptop; the queue loads 50 rows per page.

## 9. Configuration

Settings come from environment variables, validated at start. Secrets are read from mounted files (`*_FILE` variables) and never from `.env` in non-development environments.

| Variable | Secret | Purpose |
| --- | --- | --- |
| `DATABASE_URL` | yes (password from file) | PostgreSQL connection |
| `REDIS_URL` | yes if authenticated | Limits, breaker, queue broker |
| `OBJECT_STORE_BUCKET`, `OBJECT_STORE_ENDPOINT` | no | Batch and attachment storage |
| `OIDC_ISSUER`, `OIDC_CLIENT_ID` | no | Identity provider |
| `OIDC_CLIENT_SECRET_FILE` | yes | BFF client secret |
| `SESSION_KEY_FILE` | yes | Session cookie signing |
| `AUDIT_HASH_KEY_FILE` | yes | Optional HMAC key for the audit chain |
| `MODEL_PRIMARY` | no | `claude` (default) or `self_hosted` (ADR-008); install setting, change audited with four-eyes |
| `CLAUDE_BASE_URL`, `CLAUDE_API_KEY_FILE`, `CLAUDE_MODEL` | key: yes | Primary provider in `claude` mode; must be absent in `self_hosted` mode |
| `FALLBACK_BASE_URL`, `FALLBACK_MODEL` | no | In-cluster model: fallback, or primary in `self_hosted` mode |
| `JURISDICTION_PROFILE` | no | Default profile at install (`IN` or `US`); later changes through the admin module |
| `TRIAGE_MODEL_DIR` | no | Local path or bucket prefix for approved triage model artefacts |
| `NETWORK_MAX_DEPTH`, `NETWORK_MAX_NODES` | no | Bounds for subgraph queries |
| `MODEL_ALLOWLIST` | no | Model IDs permitted (P03) |
| `TOKEN_BUDGET_TENANT_DAILY`, `TOKEN_BUDGET_USER_DAILY` | no | Budgets (FR-AI-04) |
| `RATE_LIMIT_PER_USER_MIN` | no | Route limits (default 10 on drafting and onboarding) |
| `BREAKER_FAILURE_THRESHOLD`, `BREAKER_COOLDOWN_S` | no | Breaker settings |
| `SANCTIONS_MATCH_THRESHOLD` | no | Screening threshold (versioned in admin) |
| `FACE_MATCH_THRESHOLD` | no | Triage threshold (calibrated, versioned) |
| `REAUTH_MAX_AGE_S` | no | Sensitive action window (default 900) |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | no | Collector |
| `FEATURE_FLAGS_SOURCE` | no | Flag store |

ZDR header: the prototype sends `X-Zero-Data-Retention`, which is a placeholder. Confirm the header with the provider before MVP-1 (PRD_v2 section 12).

## 10. Observability

- **Traces:** one trace per request and per job. Span attributes: `tenant.id`, `actor.id` (pseudonymous), `case.id`, `model.provider`, `model.purpose`, `guardrail.control` and `guardrail.decision`. No prompt or narrative text.
- **Metrics:** `triage_scoring_duration_seconds`, `triage_score_distribution` (for drift), `alerts_ingested_total{source}`, `closure_notes_total`, `drafting_duration_seconds` (histogram), `llm_fallback_total{reason}`, `guardrail_block_total{control}`, `queue_depth{queue}`, `job_failures_total{queue}`, `audit_write_failures_total` (alert at 1), `http_request_duration_seconds`.
- **Logs:** JSON, with an allowlist of fields. A log line for a failure carries the error type and the control ID, not the input.
- **Alerts:** on audit write failure, on chain verification break, on breaker open for more than 5 min, on drafting p95 above 3 min, on queue depth above threshold for 10 min.

## 11. Testing hooks

- Every external dependency (IdP, model providers, vendor webhook, object store) has an interface and a fake used by the default test run.
- The clock is injectable for SLA, retention and re-auth tests.
- Test data comes from `tests/fixtures/` only, generated with a seed. Card-shaped and identity-shaped values are synthetic and checksum-valid where a test needs that.

## 12. Migration sequence

1. **MVP-0:** new backend skeleton with the `identity`, `ai_gateway`, `audit` and `platform` modules. The guardrail registry and masking move unchanged. The prototype's tests are ported first and must pass before any feature moves.
2. **MVP-1:** synthetic data generator, then `ingestion` (transactions and external alerts), `admin` jurisdiction profiles, `detection` (Starter Rules), `cases`, `triage`, `screening`, `sar` (SAR and closure notes), `reporting` (outcome metrics). Each ported module keeps the prototype's behaviour under a golden-file test before the old code path is removed.
3. **MVP-N:** `network` module.
4. **MVP-2:** wire the already-built `kyc` module to real sign-in and add the remaining KYC features; the vendor attestation replaces any ID handling.
5. **Retirement:** Streamlit is removed when the React screens reach parity on the prototype's acceptance list. `users.db` and the mock issuer are not deployed to production.
