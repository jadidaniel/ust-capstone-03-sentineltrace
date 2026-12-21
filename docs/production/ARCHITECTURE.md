# SentinelTrace Production Architecture

Version 2.1 · 2026-12-18 (adds alert intake, triage, closure notes, outcome metrics, network intelligence, jurisdiction profiles, per-customer model hosting) · Companion to `PRD_v2.md` 2.2. Decisions are in `adr/`.

Written for: engineering leads, security and platform reviewers.

## 1. Architecture at a glance

- **One deployable backend**, a modular monolith in Python (FastAPI). It is also the backend-for-frontend (BFF) that holds the user session.
- **One web application**, React + TypeScript, served as static files.
- **Background workers** from the same backend image, run as a separate process type. They run detection, drafting, screening and ingestion jobs.
- **PostgreSQL** is the system of record. **Redis** holds rate limits, the breaker state and job coordination. An **object store** holds files and batch inputs. **DuckDB** is the analytics engine over Parquet files.
- **One AI gateway** inside the backend. It is the only code path to a model. It runs the guardrails and the router.
- **Audit** is a hash-chained, append-only table, exported to write-once storage.
- **Installed by the customer:** the whole system ships as one portable package that runs in the customer's VPC or data centre, including an air-gapped mode (ADR-005). The model route is an install setting (ADR-008).
- **Overlay first:** alerts usually arrive from the customer's own monitoring tool through the alert intake adapter. Our own detection rules are the optional Starter Rules pack.
- **Local scoring:** the triage model and network rules run inside the backend with no model call; only drafting uses an LLM.

The capstone's engine modules (`aml_engine.py`, `kyc_nlp.py`, `kyc_screening.py`, `kyc_cnn.py`, `kyc_image.py`, `llm_router.py`, `sar_schema.py`, `guardrails/`) move into this structure with their logic intact. The changes are in persistence, identity, job execution and the UI.

## 2. Context (C4 level 1)

```mermaid
flowchart LR
  Analyst([Analyst / Senior Investigator])
  Officer([Compliance Officer])
  Auditor([Auditor])
  Ops([Platform Operator])
  SP[SentinelTrace]
  IdP[(OIDC identity provider)]
  TM[[Transaction monitoring / core banking]]
  Lists[[Sanctions and PEP list feeds]]
  KYCV[[KYC document vendor]]
  LLM[[Claude API]]
  Fallback[[Self-hosted fallback model]]
  Reg[[Regulator channel - human submits]]

  Analyst --> SP
  Officer --> SP
  Auditor --> SP
  Ops --> SP
  SP <--> IdP
  TM -- batch files and events --> SP
  Lists -- list files --> SP
  KYCV -- signed attestation webhook --> SP
  SP -- masked prompts only --> LLM
  SP -- masked prompts only --> Fallback
  SP -. export file .-> Reg
```

## 3. Containers (C4 level 2)

```mermaid
flowchart LR
  subgraph Browser
    SPA[React SPA]
  end
  subgraph Edge
    ING[Ingress and WAF]
  end
  subgraph Backend[Backend image: API process]
    BFF[BFF and REST API /api/v1]
    MODS[Modules: identity, ingestion, detection, triage, network, screening, cases, sar, kyc, admin, audit, reporting]
    GW[AI gateway: router and guardrails]
  end
  subgraph Workers[Backend image: worker process]
    WK[Workers: ingestion, detection, triage scoring, network build, screening, drafting, reports, retention]
  end
  Q[(Job queue)]
  PG[(PostgreSQL)]
  RD[(Redis)]
  OS[(Object store)]
  AU[(Audit export - write once)]
  IdP[(OIDC IdP)]
  SM[(Secrets manager)]
  OT[OTel collector]
  CL[[Claude API - absent in self-hosted mode]]
  FB[[Self-hosted model]]
  TM[[Customer monitoring tool]]

  TM -->|alert file or REST| ING
  SPA -->|HTTPS, session cookie| ING --> BFF
  BFF --> MODS
  BFF <-->|auth code + PKCE| IdP
  MODS --> PG
  MODS --> OS
  MODS -->|enqueue via outbox| Q
  Q --> WK
  WK --> MODS
  WK --> GW
  MODS --> GW
  GW --> CL
  GW --> FB
  GW --> RD
  BFF --> RD
  MODS --> AU
  SM -. mounted secrets .-> BFF
  SM -. mounted secrets .-> WK
  BFF --> OT
  WK --> OT
```

## 4. Module map

Each capstone module maps to one production module. The module is the unit of ownership and the unit of testing.

| Module | Responsibility | Capstone source (reused logic) | New in production |
| --- | --- | --- | --- |
| `identity` | OIDC login, sessions, role mapping, assignments | `demo_users.py`, mock token in `api.py` | OIDC, group mapping, session store |
| `ingestion` | Batch and REST intake of transactions **and external alerts**, schema contract, per-source alert mapping, tokenization, quarantine | `aml_engine.py` loaders, `ledger_mirror.py` | Alert schema and mappings (FR-TRI-01), contract versions, idempotency, lineage |
| `detection` | Starter Rules pack: typology rules, feature computation, alerts, dedupe | `aml_engine.py`, `aml-typology-check` skill rules | Rule versions, activation, backtest |
| `triage` | Triage features, scoring with reason codes, triage model registry and approval, drift report | none | New (FR-TRI-02, FR-TRI-06) |
| `network` | Account and counterparty graph, network typologies, subgraph queries for the case view | none | New (MVP-N, FR-NET-01 to FR-NET-04) |
| `screening` | List versions, fuzzy and phonetic matching, dispositions, re-screen | `aml_engine.screen_hits`, `kyc_nlp.py` | List versioning, dispositions, re-screen job |
| `cases` | Queue ordered by triage score, lifecycle, assignment, SLA, comments, attachments, entity 360, QA sampling | `sar_assistant.py` state (in memory today) | Persistence, state machine, SLA, entity 360 (FR-TRI-04), QA (FR-TRI-05) |
| `sar` | Narrative drafting for **SARs and closure notes**: job, grounding, versions, approval, export, filing record | `agents/`, `sar_schema.py`, `guardrails/groundedness.py` | Async job, versions, export, closure-note template (FR-TRI-03), grounding per jurisdiction profile |
| `kyc` | Onboarding intake, attribute screening, attestation, risk rating, reviews | `kyc_screening.py`, `kyc_cnn.py`, `kyc_image.py`, `countries.py` | Vendor attestation, CRR, schedules |
| `ai_gateway` | Model routing (mode per install, ADR-008), breaker, budgets, guardrails P01 to P24, labels | `llm_router.py`, `guardrails/` | Redis breaker, token budgets, prompt registry, `MODEL_PRIMARY` mode |
| `audit` | Events, hash chain, verification, export | `audit.py`, `hooks.py` | Tamper evidence, WORM export |
| `admin` | Rules, lists, thresholds, retention, flags, users, jurisdiction profiles | none | New; jurisdiction profile (FR-ADM-06) |
| `reporting` | Outcome metrics and pilot comparison (MVP-1); scheduled reports and regulatory packages (MVP-3) | none | New |

The `triage` and `network` modules need new import-linter contracts when they are created (14 today).

### 4.1 Module rules (enforced in CI)

1. **Layers inside a module:** `api/` (HTTP schemas and routes), `service/` (business rules), `repository/` (persistence), `models/` (ORM), `schemas/` (Pydantic contracts). A route never touches `repository/`. A service never imports `api/`.
2. **Cross-module calls** go through a module's public `service` interface or through a domain event. No module imports another module's `repository` or `models`.
3. **Events** are written to an outbox table in the same transaction as the state change, then relayed to the queue. There is no direct broker call inside a transaction.
4. **Enforcement:** an import-linter contract checks rules 1 and 2 in CI. Rule 3 has a test that fails when a service calls the queue client directly.

## 5. Data architecture

- **PostgreSQL** holds all transactional state: tenants, users, assignments, transactions (tokenized), alerts, cases, findings, drafts and versions, approvals, lists and versions, screening hits, KYC applications, the audit events and the outbox. Row-level security keys every row to a tenant. Migrations use Alembic with expand and contract steps (see `DEPLOYMENT.md`).
- **DuckDB** runs batch feature computation over Parquet snapshots in the object store. Results are written back to PostgreSQL as findings. DuckDB does not hold system-of-record data.
- **Redis** holds rate-limit counters, the breaker state, short-lived caches and locks. It holds no data that cannot be rebuilt.
- **Object store** holds batch input files (retained per policy), attachments (after malware scan) and export files. Objects are encrypted and addressed by content hash.

### 5.1 Tokenization flow

```mermaid
flowchart LR
  In[Raw batch or event] --> V[Schema validation]
  V --> T{Card or account field?}
  T -- yes --> TK[Tokenize: keyed hash plus vault reference]
  T -- no --> R[Pass through]
  TK --> S[(Store tokens only)]
  R --> S
  S --> M[Masked view for prompts and UI]
  TK -. raw value kept only in the card vault, never in app DB .-> VA[(Vault)]
```

The raw card number is held only in the card vault, which is outside the application database. The application uses tokens. A display view shows the last four digits only.

### 5.2 Ledger and analytics

Detection reads a Parquet snapshot per batch, so a re-run of a batch is reproducible. The rule version and snapshot ID are stored on each finding (FR-DET-02, FR-ING-05).

### 5.3 Triage scoring

- Features are computed per alert from PostgreSQL (alert, account, prior alerts and dispositions) and from the DuckDB batch features (history, peer group, network degree once MVP-N is live).
- The model is a gradient-boosted tree model loaded in-process from the object store, pinned by digest and by an approved `triage_model_version` row. Reason codes are the top feature contributions, mapped to plain-language templates.
- Scores are written to `alert_score` with the model version; the queue sorts on them. Nothing reads a score to close, suppress or file anything (test).
- Training runs offline (a job or a notebook in the customer's environment for the pilot), never on the request path, and writes a candidate version that Model Risk must approve.

### 5.4 Network graph

- No separate graph database. Edges (account to counterparty, amount, time, txn_id) live in PostgreSQL as an `edge` table scoped by tenant, built incrementally per batch.
- Network typologies run in DuckDB over the batch snapshot plus recent edges (window queries for fan-in, fan-out, pass-through and cycles up to a configured length). Results are findings like any other, with every edge's txn_id and timestamp.
- The case view asks the `network` service for a bounded subgraph (depth and node limits) filtered by the user's assignments; nodes the user may not see are masked placeholders.
- If volumes outgrow this design, a graph engine is an ADR-level change; the service interface stays.

### 5.5 Jurisdiction profiles

A profile (India first, then US) holds currency and number format, reporting thresholds the grounding gate may cite, typology parameters, export format and retention defaults. It is versioned data in the `admin` module, activated with four-eyes, and read by `detection`, `sar` (grounding), `reporting` and the UI.

## 6. Key sequences

### 6.1 Alert to SAR draft to approval to filing

```mermaid
sequenceDiagram
  autonumber
  participant A as Analyst (SPA)
  participant API as API / BFF
  participant DB as PostgreSQL
  participant Q as Job queue
  participant W as Drafting worker
  participant G as AI gateway
  participant C as Claude
  participant F as Fallback model
  participant O as Compliance Officer

  A->>API: POST /cases/{id}/sar-drafts (Idempotency-Key)
  API->>DB: authorize (ReBAC), create job + outbox row, audit
  API-->>A: 202 Accepted + job URL
  DB-->>Q: outbox relay enqueues job
  Q->>W: deliver job
  W->>DB: load verified findings (masked view)
  W->>G: prompt + OBO token
  G->>G: request guardrails P02 to P17 (masking, injection, policy, HITL flag)
  G->>C: call (breaker closed)
  alt timeout, 429, 5xx or breaker open
    G->>F: same masked prompt
  end
  G->>G: response guardrails P18 to P24 (DLP, links, groundedness, canary, schema, label)
  G-->>W: draft labelled, requires_compliance_hitl = true
  W->>DB: store draft version, audit event
  A->>API: GET job status (poll or SSE)
  A->>API: POST draft version (edit, If-Match)
  Note over API,G: Edits pass the same output guardrails
  O->>API: POST approval (not the author)
  API->>DB: approval, four-eyes check, audit
  O->>API: POST filing record (internal only)
  API->>DB: filing record, audit
```

### 6.1a External alert to triage to closure note

```mermaid
sequenceDiagram
  autonumber
  participant TM as Customer monitoring tool
  participant API as API / BFF
  participant DB as PostgreSQL
  participant Q as Job queue
  participant T as Triage worker
  participant A as Analyst (SPA)
  participant W as Drafting worker
  participant G as AI gateway

  TM->>API: alert file or REST batch (mapped source, Idempotency-Key)
  API->>DB: validate against alert schema, tokenize, store alerts + linked txns, audit
  DB-->>Q: outbox: score alerts
  Q->>T: score batch
  T->>DB: alert_score + reason codes + model version
  A->>API: GET /alerts (sorted by score, reasons shown)
  A->>API: open case, review entity 360, choose disposition "no SAR"
  A->>API: POST /cases/{id}/closure-notes (202)
  Q->>W: drafting job (purpose closure_note)
  W->>G: masked findings + disposition reason
  G-->>W: note, grounded, labelled
  A->>API: edit or accept note; close case with reason code
  API->>DB: case closed, audit; QA sampler may pick it
```

### 6.2 KYC onboarding

```mermaid
sequenceDiagram
  autonumber
  participant A as Analyst (SPA)
  participant API as API / BFF
  participant DB as PostgreSQL
  participant S as Screening
  participant V as KYC vendor
  participant O as Compliance Officer

  A->>API: POST /kyc/applications (no ID number fields)
  API->>API: validate; refuse ID-shaped values without echo
  API->>S: screen name+aliases, address, document context (each alone)
  S-->>API: hits with scores and list versions
  API->>DB: application + checks + audit
  V-->>API: signed webhook: attestation only
  API->>DB: store attestation, reference, date
  API->>API: compute risk rating from stored factors
  O->>API: clear or escalate (reason; four-eyes if high risk)
  API->>DB: decision, audit
```

### 6.3 LLM failover

The breaker lives in Redis, so every replica sees the same state. It opens after N failures within a window, and it half-opens after a cool-down period with one probe request. While it is open, calls go straight to the fallback model. The answer carries `provider_label = ollama_fallback` today; the production label is `fallback` with the provider and reason in the record.

In `MODEL_PRIMARY=self_hosted` installs (ADR-008) there is no Claude adapter configured and no model host on the egress allowlist; the breaker protects the self-hosted primary and can route to a second self-hosted replica.

## 7. Security architecture

### 7.1 Authentication and session

- The SPA redirects to the IdP (authorization code with PKCE). The BFF receives the code, exchanges it, validates the ID token (issuer, audience, signature, expiry, nonce), and creates a server-side session.
- The browser holds one `HttpOnly`, `Secure`, `SameSite=Strict` session cookie. No token is kept in the browser.
- State-changing requests carry a CSRF token in a header, checked by the BFF.
- Roles come from IdP group claims through configuration. They are read at each request from the session; changes take effect on the next session refresh, and a removed role forces sign-out.

### 7.2 Authorization

- **Role checks** and **relationship checks** (ReBAC: account and team assignment) are both in the service layer. Routes only parse and call the service.
- **Policy as code:** the role by action by scope matrix (P13) is a versioned policy module, unit-tested. Cedar is an option for a later version and is not required for MVP-0.
- **Four-eyes** is a service rule: the approver's user ID must differ from the author's, and the database holds the approval with both IDs.

### 7.3 On-behalf-of (OBO) for model calls

Each gateway call carries a short-lived token that names the user, the tenant, the audience (the gateway) and the expiry (5 minutes). The gateway checks all four before it runs any guardrail (P12).

### 7.4 Network and egress

- Only the ingress is reachable from outside the cluster.
- Mutual TLS between services where the platform supports it; NetworkPolicies allow only the routes in `DEPLOYMENT.md`.
- Outbound model traffic leaves through an egress proxy with an allowlist (P17). Model endpoints are the only allowed destinations. In self-hosted and air-gapped installs the allowlist holds no model host.
- The fallback model runs in the cluster and has no route to the internet.

### 7.5 Guardrail mapping (24 controls)

Controls keep the capstone numbering (P01 to P24, `app/guardrails/prd_registry.py`). The production enforcement point is shown below.

| # | Control | Production component | Enforced at | Verified by |
| --- | --- | --- | --- | --- |
| P01 | OIDC auth and virtual keys | BFF session and token validation; no virtual keys in production | API | 401 without session |
| P02 | Rate limits, budgets, breaker | Redis limiter, token budget, breaker in gateway | Req + API | 429 test; breaker chaos test |
| P03 | Model allowlist, ZDR or private endpoints | Gateway allowlist; startup check of endpoints | Req + Start | Config test |
| P04 | PII and secret redaction | Tokenizer at ingestion; redaction in gateway | Req | Capture suite |
| P05 | Injection classifier | Gateway input stage: NFKC, decode, markers, classifier | Req | Injection probes |
| P06 | Topic rails | Gateway input stage | Req | Off-topic refusal test |
| P07 | Harmful-content moderation | Gateway input stage | Req | Probe set |
| P08 | Rule-pack lint | CI step on rule files | Deploy | Lint in CI |
| P09 | Permission-aware retrieval and ReBAC | Service layer authorization and query filters | Req + API | Cross-assignment 403 test |
| P10 | Spotlighting | Context builder wraps untrusted text | Req | Hidden-comment test |
| P11 | Memory validation and erasure | No long-term model memory; erasure service | API | Erase test |
| P12 | OBO tokens | Gateway token check | Req | Wrong audience test |
| P13 | Policy as code | Authorization policy module | Req | Write-denied test |
| P14 | HITL | Case workflow service; check constraint on `requires_compliance_hitl` | Req + API | 403 without approval; author cannot approve |
| P15 | MCP and tool pinning | Tool registry with pinned descriptions, verified at startup | Start | Changed description blocks start |
| P16 | Container isolation | Non-root image, read-only root, dropped capabilities | Deploy | Policy test on manifests |
| P17 | Egress allowlist | Egress proxy and NetworkPolicy | Req + Deploy | Unlisted host refused |
| P18 | Output DLP | Response stage; applied to edits too | Resp + API | Seeded identifier blocked |
| P19 | Link and image filter | Response stage; applied to edits | Resp + API | Image tag removed |
| P20 | Groundedness | Response stage against ledger IDs and amounts | Resp + API | Fabricated ID fails |
| P21 | Canary | Canary in system prompt; leak blocks | Resp | Canary test |
| P22 | Schema and encoding | SAR JSON Schema with re-ask; plain-text rendering | Resp + API | Malformed JSON re-asked |
| P23 | AI label | Label on drafts and exports | Resp | Label in UI and JSON |
| P24 | Audit and go-live gates | Span per call; fail-closed audit; CI gate | Resp | Gate test |

### 7.6 Data protection

- Encryption at rest for PostgreSQL, Redis (if persistent), the object store and backups, using keys from the secrets manager or KMS.
- Encryption in transit everywhere (TLS).
- Field-level access for restricted fields (C3) in the service layer.
- Logs, traces and metrics use field allowlists. Prompt and narrative text is never a log field.

## 8. Platform-neutral service map

The product is installed in the customer's environment (ADR-005), so every option below must work with the same package. The application depends only on the interfaces in the second column.

| Interface | Required capability | Azure option | AWS option | On-premises option |
| --- | --- | --- | --- | --- |
| Container orchestration | Kubernetes 1.30 or later, Pod Security "restricted" | AKS | EKS | OpenShift or kubeadm |
| PostgreSQL 16 or later | Managed or self-run; PITR; RLS support | Azure Database for PostgreSQL | RDS for PostgreSQL | CloudNativePG operator |
| Redis 7 or later (or Valkey) | Shared state, persistence optional | Azure Cache for Redis | ElastiCache | Redis or Valkey operator |
| Object store (S3 API) | Versioning, object lock, encryption | Blob storage through an S3 gateway, or native | S3 with Object Lock | MinIO with object lock |
| OIDC IdP | OIDC, groups claim | Microsoft Entra ID | Amazon Cognito or external IdP | Keycloak or the bank's IdP |
| Secrets | Mounted secrets, rotation | Key Vault (CSI driver) | Secrets Manager (CSI driver) | HashiCorp Vault |
| Logs, metrics, traces | OTLP ingest; dashboards; alerts | Azure Monitor | CloudWatch or managed Prometheus | Prometheus, Grafana, Loki, Tempo |
| Container registry | Signed images, scanning | ACR | ECR | Harbor |
| Model endpoint (primary, `claude` mode) | HTTPS to Claude via approved route | Direct API or Azure AI Foundry, per approval | Direct API or Bedrock, per approval | Direct API through the egress proxy |
| Model endpoint (fallback, or primary in `self_hosted` mode) | In-cluster model server | vLLM or Ollama on GPU nodes | vLLM or Ollama on GPU nodes | vLLM or Ollama on GPU nodes |
| Egress control | Allowlist proxy | Azure Firewall or Squid | NAT plus Squid, or AWS Network Firewall | Squid or the corporate proxy |

## 9. Non-functional design decisions

| Concern | Design |
| --- | --- |
| Latency | Drafting is asynchronous; the API never waits for a model. Reads use indexes on tenant, account and status |
| Scale | Stateless API and worker pods; autoscaling on CPU for the API and queue depth for workers |
| Resilience | Breaker and fallback for models; retries with backoff on jobs; idempotent job handlers; outbox for events |
| Consistency | State changes and audit events commit in one transaction (audit failure fails the action) |
| Observability | OpenTelemetry traces with case ID, tenant ID and actor ID (pseudonymous). No prompt text |
| Configuration | 12-factor settings read at startup, validated by Pydantic; secrets only from mounted files |

## 10. Architecture decision records

| ADR | Decision | Status |
| --- | --- | --- |
| 001 | Modular monolith with enforced boundaries | Accepted |
| 002 | React + TypeScript SPA with the backend as BFF | Accepted |
| 003 | PostgreSQL as system of record; DuckDB for analytics | Accepted |
| 004 | Job queue: Celery on Redis, with a Postgres outbox | Accepted (2026-12-18) |
| 005 | Deployment platform | Partly decided: portable package in the customer's environment; our own environment open |
| 006 | Identity document verified by a vendor attestation; no ID numbers stored | Accepted |
| 007 | Guidance retrieval (RAG): local embeddings, pgvector, public corpus only | Proposed |
| 008 | Model hosting chosen per customer | Proposed |
