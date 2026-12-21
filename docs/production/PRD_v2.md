# SentinelTrace Production PRD v2.0

Version 2.2 · 2026-12-18 (product direction from `PRODUCT_PLAN.md`: overlay copilot, alert triage, closure notes, outcome metrics, India first, network intelligence, per-customer model hosting) · Earlier: 2.1 added guidance retrieval (FR-RAG) · Status: draft for review · Successor for production scope to `docs/PRD.md` v1.1 (which stays as the capstone record).

Written for: product owner, compliance reviewers and engineering leads.

## 1. Purpose of this revamp

The capstone prototype proved the core loop: detect suspicious activity, screen counterparties and customers, draft a grounded SAR narrative, and require a Compliance Officer to approve it. It is still a demo. Its cases and onboarding records live in memory, its sign-in uses a mock issuer, it loads 50 synthetic transactions from CSV, every model call blocks the request, and nothing runs as a background job.

### 1.1 Product direction (v2.2)

The product decisions of 2026-12-17 are recorded in `PRODUCT_PLAN.md` section 9. In short:
- **Overlay copilot:** SentinelTrace sits on top of the institution's existing monitoring and screening tools. It takes their alerts in, triages them, assembles the evidence and drafts a grounded closure note or SAR for a human to approve. Our own typology rules remain as an optional Starter Rules pack for institutions without a monitoring tool.
- **First market:** mid-size Indian banks and NBFCs (RBI, FIU-IND, DPDP). Jurisdiction rules (reporting thresholds, currency, export format, retention) are configuration, India first.
- **Lead feature:** alert triage with reason codes plus closure-note drafting, because most alerts end with no SAR. SAR drafting stays.
- **Deployment:** a portable package installed in the customer's VPC or data centre (ADR-005).
- **Model hosting:** chosen per customer: Claude through an approved route by default, or the self-hosted model as primary where external calls are not allowed (ADR-008).
- **Release order:** MVP-0, MVP-1, internal pilot, MVP-N (network intelligence) alongside an external design-partner pilot, then MVP-2 and MVP-3.

This PRD defines the production product: its MVPs, its functional and non-functional requirements, and the rules any build must meet. The technical design is in `ARCHITECTURE.md` and `TECH_SPEC.md`. The release gates are in `TEST_STRATEGY.md`, and the release path is in `DEPLOYMENT.md`.

## 2. Product principles

1. **A human decides.** No SAR is filed and no account is frozen without a named, listed officer. Model output is a draft.
2. **Grounded or rejected.** Every transaction ID, amount and timestamp in a draft must exist in the ledger. Otherwise the draft is refused.
3. **No government ID numbers.** Aadhaar, PAN-card, passport, SSN and licence numbers are never requested, stored, processed or shown. Card (PAN) and account numbers are tokenized at the ingestion boundary.
4. **Deny by default.** Unknown role, missing session or unassigned account is refused in the service layer.
5. **Every action leaves a trace.** Each model call, view of restricted data, review, approval, filing, erase and admin change writes an audit event. If the audit write fails, the action fails.
6. **Synthetic data outside production.** Only production holds real data, and no non-production environment copies it.

Note on terms: in this document "PAN" means a payment card number (Primary Account Number), not the Indian PAN-card tax ID.

## 3. Personas and roles

| Role (IdP group mapped by config) | Who | Can | Cannot |
| --- | --- | --- | --- |
| Analyst | AML investigator | Work alerts and cases for assigned accounts; screen customers; disposition hits; draft SARs; comment | Approve, file, erase, change rules |
| Senior Investigator | Team lead | Analyst rights across the team; reassign cases; escalate | Approve a draft they authored |
| Compliance Officer (MLRO) | Listed officer | Approve, reject, record internal filing, clear or escalate KYC, activate rules with a second approver, erase | Approve their own draft (four-eyes) |
| Admin | Platform or compliance administrator | Users, assignments, thresholds and list sources (with four-eyes activation), retention settings, feature flags | See case narratives unless also an investigator |
| Auditor | Internal audit (read only) | Search and export audit events and case trails | Change any record |
| Platform Operator | DevOps / SRE | Health, guardrail status, queue and job metrics | See customer-level or narrative data |
| QA Reviewer | Investigation quality assurance | Review sampled closed cases against a checklist; record QA outcome and feedback | Change a case outcome or approve a draft |
| Model Risk Validator | MRM team (MVP-1 for the triage model, MVP-3 for the registry) | Read evaluation results, model and prompt registry | Change prompts or models |

Role changes come from the IdP group mapping, never from a request body.

## 4. MVP definitions

Each MVP is shippable on its own and has exit criteria. The release order is MVP-0, MVP-1, then MVP-N (network intelligence) alongside the external pilot, then MVP-2 and MVP-3. MVP-2 keeps its number because much of its backend already exists (`backend/app/modules/kyc/`); only its release moves later.

### MVP-0: Production foundation

**Goal:** move the prototype's controls onto a production base, with no new investigation features.

**Included:**
- OIDC sign-in through a backend-for-frontend (BFF), with group-to-role mapping
- PostgreSQL persistence for every store that is in memory today
- Background worker and job queue for drafting
- React + TypeScript application shell and the first screens (login, alert queue placeholder, admin placeholder)
- Secrets from a secrets manager, not `.env`
- CI/CD with the test gates in `TEST_STRATEGY.md`
- Observability: traces, metrics, structured logs, health endpoints
- All 24 guardrails registered and enforced on the new stack, with the masking capture suite

**Exit criteria:**
- Sign-in works against a real OIDC issuer in a non-production environment.
- A restart keeps every case, draft and onboarding record.
- The masking capture suite shows 0 leaks across the full pipeline.
- The guardrail test gate (`tests/test_guardrails_24.py`, re-pointed to the new stack) passes.
- The image is deployed from CI to a non-production cluster by the pipeline alone.

### MVP-1: Investigation copilot (alert to closure or SAR)

**Goal:** an analyst takes an alert from the institution's own monitoring tool (or from the Starter Rules), sees it ranked with reasons, and closes it with an approved closure note or an approved, internally filed SAR record, with a full audit trail and outcome metrics.

**Users:** Analyst, Senior Investigator, Compliance Officer, QA Reviewer, Auditor, Admin, Model Risk Validator (triage model).

**Included:** alert intake adapter for external tools (FR-TRI-01); triage score with reason codes (FR-TRI-02); closure-note drafting with the same grounding gate (FR-TRI-03); entity 360 case summary (FR-TRI-04); QA sampling (FR-TRI-05); outcome metrics dashboard (FR-OUT-01 to FR-OUT-03); jurisdiction configuration with India as the first profile (FR-ADM-06); a synthetic Indian data generator for development, evaluation and the internal pilot (FR-OUT-04); batch and REST ingestion; the typology rules engine as versioned configuration; the alert queue and case workflow with assignment, SLA timers and four-eyes; sanctions and PEP screening against versioned lists with dispositions; asynchronous 5Ws SAR drafting with grounding; guidance retrieval (RAG) over a public regulatory corpus, with a retrieval-only guidance panel (FR-RAG-01 to FR-RAG-09); officer edit versions; approval; PDF and JSON export; the tamper-evident audit chain and auditor search; retention policies and legal hold.

**Exit criteria:**
- Alerts from a generic external file (CSV or JSON in the published alert schema) load with their transactions; a file that breaks the schema is rejected with field names and row numbers only.
- Every alert shows a triage score and at least one reason code; no route or job closes an alert without an analyst (negative test).
- Closure notes pass the same grounding gate as SARs: 0 fabricated transaction IDs, amounts or timestamps across the closure-note golden set.
- The triage model has a validation pack (reason codes, stability, bias checks on synthetic data) signed by the Model Risk Validator role before it ranks a live queue.
- The outcome dashboard shows time-to-close, alerts per analyst per day, triage precision, QA pass rate and officer edit distance, and the figures match the audit data on a sample.
- With the India profile active, amounts show in INR and the grounding gate accepts the configured reporting threshold (for example the ₹10 lakh CTR figure) instead of the US $10,000 figure.
- The five seeded accounts run end to end. ACC-9042 yields the structuring finding (4 deposits of $9,800 in 4 days).
- Drafting p95 is under 3 minutes end to end, including queue wait, on both providers.
- 0 fabricated transaction IDs, amounts or timestamps across the groundedness golden set.
- 0 raw card, IBAN, Aadhaar or SSN values in captured prompts.
- A forced provider failure returns a labelled answer from the fallback.
- No filing without a listed approver who is not the author.
- With retrieval on, 0 fabricated transaction IDs, amounts or timestamps across the groundedness golden set, including a set where the corpus is seeded with fabricated values.
- Retrieval golden set meets the agreed recall@k, and no embedding call leaves the cluster (egress test).

### MVP-N: Network intelligence (first add-on)

**Goal:** find mule accounts and pass-through rings that single-account rules miss, starting with UPI and IMPS patterns.

**Users:** Analyst, Senior Investigator, Compliance Officer.

**Included:** account and counterparty graph built from ingested transactions (FR-NET-01); network typologies: fan-in, fan-out, rapid pass-through, circular flows, shared device or address attributes where the institution supplies them (FR-NET-02); a network view in the case with the evidence txn_ids (FR-NET-03); network findings feed the triage score and the grounded drafts (FR-NET-04).

**Exit criteria:**
- The synthetic mule-ring set is found with the agreed recall, and each network finding cites the txn_ids and timestamps of every edge it relies on.
- A network finding in a draft passes the grounding gate like any other finding.
- Graph build and network rules for one day of the MVP-1 sizing finish inside the batch window (NFR-03).
- No network finding freezes, blocks or closes anything; it raises or enriches an alert for a human.

### MVP-2: KYC onboarding and periodic review

**Goal:** screen new customers and keep existing customers screened as lists change.

**Users:** KYC operations, Compliance Officer, Analyst.

**Included:** onboarding intake with attribute-level screening; vendor-based document attestation (ADR-006); photo triage with a calibrated threshold; customer risk rating; periodic review schedules; event-driven review (FR-KYC-09); re-screening when a list version changes; explainable screening-hit discounting (FR-SCR-06); erasure with legal-hold check; optional adverse-media connector (off by default).

**Exit criteria:**
- Each attribute (name with aliases, address, document context, photo) is screened on its own, with the same results as the prototype on its regression set.
- The face-match threshold is calibrated on a labelled, licensed dataset, and the calibration report is approved by Model Risk.
- A list change triggers re-screening within 1 hour, and new hits raise alerts.
- No ID-number field exists in the API or UI, verified by a contract test.

### MVP-3: Reporting, scale and governance

**Goal:** regulatory export packages, management information, model governance, multi-tenant operation and integrations.

**Users:** Compliance MI, Model Risk Validator, Platform Operator, tenant administrators.

**Included:** regulatory export packages (FIU-IND goAML first, then FinCEN BSA XML, as files a human submits); MI dashboards and scheduled reports; rule backtesting; model and prompt registry with approvals and evaluation records; tenant isolation for several banks or business units; Jira and ServiceNow connectors (one-way ticket creation).

**Exit criteria:**
- Export packages validate against the published schemas. The system never transmits them.
- Tenant isolation test: a user in tenant A cannot read any record of tenant B through any route.
- A candidate rule version is backtested before activation, and the report shows the alerts added and removed.
- The model registry holds an approved record for every model and prompt version in production.

## 5. Functional requirements

Status column is blank for this draft (the production build has not started). **Origin** maps to the capstone requirement in section 13.

### 5.1 Ingestion (FR-ING)

| ID | Requirement | Acceptance check | MVP | Origin |
| --- | --- | --- | --- | --- |
| FR-ING-01 | Load transactions from CSV or Parquet against a versioned schema contract | A file that breaks the contract is rejected as a whole, and the error lists field names and row numbers, never values | 1 | FR-01 |
| FR-ING-02 | Accept transaction events by REST with an `Idempotency-Key` | Two identical requests with the same key create one row and return the original response | 1 | new |
| FR-ING-03 | Tokenize card and account identifiers at the boundary | Raw values are not written to the database, logs, prompts or exports (checked by capture suite and DB scan) | 1 | FR-04 |
| FR-ING-04 | Quarantine invalid rows and load valid ones | The batch report gives counts per rule, not values | 1 | new |
| FR-ING-05 | Record lineage on every row: batch ID, source, load time, schema version | Any finding can be traced back to its batch | 1 | new |

### 5.2 Detection (FR-DET)

| ID | Requirement | Acceptance check | MVP | Origin |
| --- | --- | --- | --- | --- |
| FR-DET-01 | Run typology rules (structuring, velocity, rapid movement and round-trip, mule pattern, card exposure) from versioned configuration | ACC-9042 produces a structuring finding over 4 deposits of $9,800 within 4 days | 1 | FR-01, FR-02 |
| FR-DET-02 | Each finding carries account, txn_ids, first and last timestamp, typology, severity and rule version | Schema test; every field present for every finding | 1 | FR-02 |
| FR-DET-03 | A rule change creates a new version. Activation needs a second approver. Each finding records the rule version that produced it | Activation by the author is refused; old findings keep their version | 1 | new |
| FR-DET-04 | Backtest a candidate rule version on history and show the alerts it adds and removes before activation | Report generated for the seeded data; activation blocked until a report exists | 3 | new |
| FR-DET-05 | Collapse duplicate alerts (same account, typology and window) into one alert with the union of txn_ids | Re-running a batch does not duplicate alerts | 1 | new |

### 5.3 Screening (FR-SCR)

| ID | Requirement | Acceptance check | MVP | Origin |
| --- | --- | --- | --- | --- |
| FR-SCR-01 | Screen counterparties and customers against sanctions and PEP lists with fuzzy and phonetic matching; return score and match type | Seeded alias matches are found; threshold comes from configuration | 1 | FR-03 |
| FR-SCR-02 | Version lists by source, date and SHA-256 digest; every hit records the list version | Loading a changed file creates a new version; hits show it | 1 | FR-03 |
| FR-SCR-03 | Analysts disposition each hit (false positive, true match, needs review) with a reason. Marking "true match" needs a second approver | Dispositions are audited; self-approval refused | 1 | new |
| FR-SCR-04 | Re-screen existing customers and open cases when a list version changes; new hits raise alerts | Re-screening completes within 1 hour of a list load | 2 | new |
| FR-SCR-05 | Adverse-media screening through an optional connector, off by default | Disabled by default; enabling it is an admin action with audit | 2 | new |
| FR-SCR-06 | Explainable hit discounting: each screening hit shows the signals that matched or differed (token order, initials, phonetic key, country, date of birth where supplied) and suggests a disposition reason the analyst can accept or change | Every hit carries its signals; the suggested reason is never applied without an analyst action (test) | 2 | FR-03 |

### 5.4 Cases (FR-CASE)

| ID | Requirement | Acceptance check | MVP | Origin |
| --- | --- | --- | --- | --- |
| FR-CASE-01 | Alert queue with filters (status, severity, account, assignee, SLA state) and sorting | Queue of 1,000 alerts loads in under 1 s at p95 | 1 | new |
| FR-CASE-02 | An alert opens a case. States: New, Assigned, Investigating, Drafting, Officer review, Approved, Filed (internal), Rejected, Closed | Invalid transitions are refused by the server | 1 | FR-08 |
| FR-CASE-03 | Assignment and ReBAC: analysts see and act only on cases for accounts assigned to them or their team | Cross-assignment access returns 403; list views are filtered at query level | 1 | FR-14 |
| FR-CASE-04 | SLA timer per priority; a breach notifies the team lead | Breach event produced and audited | 1 | new |
| FR-CASE-05 | Comments and attachments; attachments stored in object storage, malware-scanned, size-limited | Infected or oversize file refused | 1 | new |
| FR-CASE-06 | Escalate a case to a Compliance Officer with a reason; the officer decides | Escalation recorded; decision audited | 1 | new |
| FR-CASE-07 | Four-eyes: the author of a SAR draft cannot approve it | Enforced in the service layer; tested | 1 | FR-06 |
| FR-CASE-08 | Close a case with a reason code (no SAR, SAR filed internally, false positive) | Closed cases are read-only except for audit | 1 | new |

### 5.5 SAR drafting and filing (FR-SAR)

| ID | Requirement | Acceptance check | MVP | Origin |
| --- | --- | --- | --- | --- |
| FR-SAR-01 | Draft a 5Ws SAR narrative (who, what, when, where, why) from verified findings only | All five sections present; schema validated | 1 | FR-05 |
| FR-SAR-02 | Every transaction ID, amount and timestamp in a draft or edit exists in the ledger | Fabricated ID fails the gate; 0 across the golden set | 1 | FR-05 |
| FR-SAR-03 | Drafting runs as an asynchronous job: queued, running, succeeded, failed, with progress | The request returns 202 in under 300 ms; end-to-end p95 under 3 min | 1 | FR-10 |
| FR-SAR-04 | Each edit creates a new version with author and diff. Concurrent edits use `If-Match` | Stale write returns 412 | 1 | FR-08 |
| FR-SAR-05 | `requires_compliance_hitl` is true on every draft and no API can set it false. Filing needs approval by a listed officer who is not the author | Filing without approval returns 403; the flag is enforced by a database check constraint | 1 | FR-06 |
| FR-SAR-06 | Export a draft as PDF and JSON. Each export carries the AI label, prompt version, provider, model ID and HITL flag | Export contract test | 1 | FR-05 |
| FR-SAR-07 | Record an internal filing decision: time, approver, version hash. The system never transmits a SAR | No outbound SAR transmission path exists (checked by egress test and code review) | 1 | FR-06 |
| FR-SAR-08 | Generate regulatory export packages (FIU-IND goAML first, then FinCEN BSA XML) for a human to submit through the regulator's channel | Packages validate against the published schema; the system has no submission client | 3 | new |
| FR-SAR-09 | Retain SAR records and versions for the configured period. A legal hold blocks erasure | Erase during legal hold returns a reason and no data is changed | 1 | new |

### 5.6 KYC onboarding (FR-KYC)

| ID | Requirement | Acceptance check | MVP | Origin |
| --- | --- | --- | --- | --- |
| FR-KYC-01 | Intake of name, aliases, address, country, mobile (stored masked), document type, issuing country, expiry and KYC status. No government ID number field | API rejects ID-shaped values in name and address without echoing them; contract test confirms no ID field | 2 | FR-11 |
| FR-KYC-02 | Screen each attribute on its own. Flag an alternate identity when a watchlist address appears under another name | Same results as prototype regression set | 2 | FR-11 |
| FR-KYC-03 | Document verification by an external vendor. The system stores only the attestation (verified, failed, not checked), the vendor reference and the date | No ID number stored, sent or logged; vendor webhook signature verified | 2 | FR-11, ADR-006 |
| FR-KYC-04 | Photo (face) screening as triage: score, `inconclusive` below the calibrated threshold, optional second opinion; never an automatic decision | Calibration report approved; decision is always human | 2 | FR-12 |
| FR-KYC-05 | Customer risk rating from configured factors (country, screening outcome, PEP status, product, channel), with the factor breakdown stored | Rating reproducible from stored factors | 2 | new |
| FR-KYC-06 | Officer clears or escalates with a reason. Clearing a high-risk customer needs four-eyes | Self-approval refused | 2 | FR-11 |
| FR-KYC-07 | Periodic review by risk rating (defaults: high 12 months, medium 24 months, low 36 months; configurable) | Due reviews appear in the queue on schedule | 2 | new |
| FR-KYC-08 | Erasure request for a KYC record, checked against legal hold and retention; a blocked erasure returns the reason | Erasure clears record and derived screening data; audit keeps IDs only | 2 | NFR-07 |
| FR-KYC-09 | Event-driven review: an alert, a screening hit after a list change, or a configured behaviour change moves the customer's next review forward, in addition to the calendar schedule | Each trigger type creates a due review with its reason; audited | 2 | new |

### 5.7 AI gateway and guardrails (FR-AI)

| ID | Requirement | Acceptance check | MVP | Origin |
| --- | --- | --- | --- | --- |
| FR-AI-01 | Every model call goes through the AI gateway. By default Claude (through an approved route) is primary and the self-hosted model is the fallback on timeout, 429, 5xx or open breaker. Per deployment, configuration can make the self-hosted model primary with no external model route at all (ADR-008). The result carries the provider used and the reason | Forced failure returns a labelled fallback answer; in self-hosted-primary mode the egress test shows no call to an external model host | 1 | FR-07 |
| FR-AI-02 | Guardrails P01 to P24 run as registered in the guardrail registry. A registered guardrail with no test cannot be enabled | Registry test; startup refuses to enable an untested control | 0 | FR-13 |
| FR-AI-03 | Prompts are versioned. The prompt version and model ID are stored on every draft | Draft record contains both fields | 1 | new |
| FR-AI-04 | Token budget per tenant and per user per day. The gateway refuses over-budget calls with a clear status | Budget test; refusal audited | 1 | NFR-05 |
| FR-AI-05 | AI label on every generated text and export | Label present in UI and JSON | 1 | FR-05 |
| FR-AI-06 | Model and prompt registry with owners, evaluation results and approval records. A new version needs Compliance approval before activation | Unapproved version cannot be routed | 3 | new |
| FR-AI-07 | PAN, IBAN, Aadhaar, SSN and secrets masked before any model call | Capture suite shows 0 raw identifiers across the full pipeline | 0 | FR-04 |
| FR-AI-08 | Circuit-breaker state is shared across API replicas (Redis). Forced failure returns a fallback answer in under 3 min | Chaos test with two replicas | 1 | FR-07 |

### 5.8 Security and access (FR-SEC)

| ID | Requirement | Acceptance check | MVP | Origin |
| --- | --- | --- | --- | --- |
| FR-SEC-01 | Sign-in via OIDC authorization code flow with PKCE, handled by the BFF. The browser holds only an `HttpOnly` session cookie | No token in browser storage or URLs (UI test) | 0 | FR-08 |
| FR-SEC-02 | Roles mapped from IdP groups by configuration: Analyst, Senior Investigator, Compliance Officer, Admin, Auditor, Platform Operator | Unknown group grants no role | 0 | FR-06 |
| FR-SEC-03 | Deny by default in the service layer: unknown role, missing session or unassigned account is refused | Negative tests on every route | 0 | FR-14 |
| FR-SEC-04 | Gateway calls carry an on-behalf-of token scoped to user, audience and expiry | Wrong audience refused | 0 | P12 |
| FR-SEC-05 | Sensitive actions (approve, file, erase, rule activation) need re-authentication within a configurable window (default 15 min) | Stale session refused with a re-auth prompt | 1 | new |
| FR-SEC-06 | CSRF protection on state-changing routes; security headers on every response | Header and CSRF tests | 0 | FR-08 |
| FR-SEC-07 | Idle timeout; forced sign-out when a role is removed | Session tests | 0 | new |

### 5.9 Audit (FR-AUD)

| ID | Requirement | Acceptance check | MVP | Origin |
| --- | --- | --- | --- | --- |
| FR-AUD-01 | Audit event for each model call, tool call, view of restricted fields, review, approval, filing, erase, admin change and sign-in, with case ID, actor ID and tenant | Span and event contract test | 0 | FR-09 |
| FR-AUD-02 | Tamper evidence: each event holds the SHA-256 of the previous event in its tenant chain; a daily job verifies the chain and reports breaks | Altered row detected by the job | 1 | new |
| FR-AUD-03 | Auditor role can search and read audit events by case, actor and date range; read only | Auditor cannot write (negative test) | 1 | new |
| FR-AUD-04 | If an audit write fails, the action fails (fail closed) | Fault-injection test | 0 | NFR-02 |
| FR-AUD-05 | Export a case's audit trail with hash verification, in a format for regulators | Export verifies with the chain verifier | 3 | new |

### 5.10 Reporting and administration (FR-RPT, FR-ADM)

| ID | Requirement | Acceptance check | MVP | Origin |
| --- | --- | --- | --- | --- |
| FR-RPT-01 | Operational dashboards: alert backlog, SLA breaches, drafting time, approval and rejection rates, failover rate | Figures match the audit data on a sample | 3 | new |
| FR-RPT-02 | Scheduled management reports (CSV, PDF) | Report content matches the dashboard | 3 | new |
| FR-ADM-01 | Admin changes rule thresholds and list sources, with four-eyes activation | Activation by author refused | 1 | new |
| FR-ADM-02 | Retention policies by record type and jurisdiction. Default 5 years for SAR and audit records | Policy applied by the retention job; legal hold respected | 1 | NFR-05 |
| FR-ADM-03 | Tenant isolation: each bank or business unit is a tenant, enforced by row-level security | Cross-tenant test suite passes | 3 | new |
| FR-ADM-04 | Create Jira or ServiceNow tickets from cases (one-way) | Ticket references the case ID, not narrative text | 3 | new |
| FR-ADM-05 | Feature flags for staged rollout by tenant and role | Flag change audited | 0 | new |
| FR-ADM-06 | Jurisdiction profile per deployment or tenant: currency and number format, reporting thresholds the grounding gate may cite, typology parameters, export format, retention defaults. India is the first profile, US the second | Switching profile changes thresholds and formats without code change; grounding test per profile; change needs four-eyes | 1 | FR-05 |

### 5.11 Guidance retrieval, RAG (FR-RAG)

Retrieval supplies wording and regulatory context only. Facts about transactions come from the ledger and the rules engine, never from retrieval.

| ID | Requirement | Acceptance check | MVP | Origin |
| --- | --- | --- | --- | --- |
| FR-RAG-01 | The corpus holds only public regulatory guidance, typology definitions and the internal SAR style guide (classes C0 and C1). Each document has an ID, version, source, licence and SHA-256 digest | A document without source or licence is refused; a changed file creates a new version | 1 | new |
| FR-RAG-02 | Embeddings come from a local open-source sentence-transformers model, pinned by name, revision and digest. No embedding call leaves the cluster | Egress test shows no outbound call while embedding; unpinned model refused at startup | 1 | new |
| FR-RAG-03 | Chunks and vectors are stored in PostgreSQL with pgvector (ADR-003). No separate vector database | Schema test; restore drill covers the index | 1 | new |
| FR-RAG-04 | Retrieval runs inside the AI gateway. Retrieved text is treated as untrusted data: P09 (ACL and tenant) and P10 (spotlighting) apply to every chunk. Top-k and a similarity floor are configuration. Below the floor, no context is added and the draft says so | Guardrail tests on retrieved chunks; floor test | 1 | P09, P10 |
| FR-RAG-05 | Retrieved text is never a source of transaction IDs, amounts or timestamps. P20 groundedness is unchanged | Golden set with fabricated values seeded in the corpus: the draft is still refused; 0 fabricated across the set | 1 | FR-05 |
| FR-RAG-06 | The retrieval query is built from the typology and finding type, not from customer or account data | Capture suite shows no account token, name or amount in any query | 1 | FR-04 |
| FR-RAG-07 | Each draft stores the document IDs, versions and passage IDs it was shown. The officer sees them, and the JSON export includes them | Draft record and export contract test | 1 | new |
| FR-RAG-08 | Retrieval golden set (typology to expected passages) with recall@k reported; a with-and-without comparison on the seeded accounts shows no drop in groundedness | Evaluation report attached to the release record | 1 | new |
| FR-RAG-09 | A retrieval-only guidance panel on the case shows relevant passages with citations. It generates no text | Panel shows source and version; no model call is made (test) | 1 | new |
| FR-RAG-10 | Indexing prior SAR narratives or case notes (class C3) is not allowed before MVP-3. It needs masking before embedding, tenant row-level security, retention, and erasure that reaches the embeddings | Design review before any C3 indexing; erase test removes vectors | 3 | FR-SAR-09, FR-KYC-08 |

### 5.12 Alert triage and closure (FR-TRI)

The triage score orders work. It never closes, suppresses or files anything.

| ID | Requirement | Acceptance check | MVP | Origin |
| --- | --- | --- | --- | --- |
| FR-TRI-01 | Alert intake adapter: accept alerts from external monitoring tools by file drop or REST in a published alert schema, with a mapping configuration per source; link each alert to the transactions behind it | A mapped sample file loads; an unmapped or broken file is rejected with field names and row numbers, never values; re-sending a batch does not duplicate alerts | 1 | new |
| FR-TRI-02 | Triage score 0 to 100 per alert from an interpretable model (for example gradient-boosted trees) over alert, account, history, peer-group and prior-disposition features, with the top reason codes in plain language. The model runs locally; no LLM is used for scoring | Every score has reason codes; the model version is stored with each score; scoring an alert makes no external call (egress test) | 1 | new |
| FR-TRI-03 | Closure-note drafting for alerts closed without a SAR, from verified findings and the analyst's disposition reason, with the same grounding gate, AI label and officer edit rules as SARs | 0 fabricated IDs, amounts or timestamps across the closure-note golden set; note cannot be finalised without an analyst action | 1 | FR-05 |
| FR-TRI-04 | Entity 360 case summary: one page with the customer, accounts, linked parties, prior alerts and outcomes, KYC status and screening hits, each item linked to its source record | Every item on the page links to an existing record; no item without a source (test) | 1 | new |
| FR-TRI-05 | QA sampling: a configurable random and risk-based sample of closed cases goes to a QA Reviewer with a checklist; the grounding gate pre-checks the note against the evidence; QA outcomes feed the metrics | Sample rate honoured over a seeded set; QA reviewer cannot change the case outcome | 1 | new |
| FR-TRI-06 | Triage model governance: training data reference, feature list, validation results and approver stored per model version; a new version ranks a live queue only after Model Risk approval; drift in score distribution is reported | Unapproved version cannot be activated (test); drift report produced on the seeded data | 1 | new |

### 5.13 Outcome metrics (FR-OUT)

| ID | Requirement | Acceptance check | MVP | Origin |
| --- | --- | --- | --- | --- |
| FR-OUT-01 | Outcome dashboard: median and p90 time-to-close, alerts closed per analyst per day, backlog age, SAR conversion by triage band, QA pass rate, officer edit distance on drafts | Figures match the audit data on a sample | 1 | FR-RPT-01 (moved forward) |
| FR-OUT-02 | Pilot comparison mode: tag cases as copilot or baseline and report the same metrics for each group | A/B report produced on the synthetic pilot set | 1 | new |
| FR-OUT-03 | Metrics are computed from audit events and case records only, with no narrative text, and are exportable as CSV | Export contains no narrative or customer text (test) | 1 | new |
| FR-OUT-04 | Synthetic data generator: reproducible (seeded) Indian and US datasets of customers, accounts, transactions and labelled alerts covering cash structuring, UPI mule rings, rapid pass-through and false-positive patterns, at sizes from the demo set up to the MVP-1 sizing | Same seed gives the same data; generator output passes the ingestion contract; no real identifiers (masking scan) | 1 | new |

Note: results on synthetic data prove workflow, grounding and usability only. Triage accuracy and ROI are claimed only from a pilot on the institution's own data.

### 5.14 Network intelligence (FR-NET)

| ID | Requirement | Acceptance check | MVP | Origin |
| --- | --- | --- | --- | --- |
| FR-NET-01 | Build an account and counterparty graph from ingested transactions, incrementally per batch, scoped by tenant | Graph rebuild and incremental update give the same result on the seeded data | N | new |
| FR-NET-02 | Network typologies as versioned rules: fan-in, fan-out, rapid pass-through (in and out within a configured window), circular flows, shared attributes supplied by the institution | Synthetic mule-ring set found at the agreed recall; rule version recorded on each finding | N | new |
| FR-NET-03 | Network view in the case: the subgraph around the alerted account with the evidence txn_ids and timestamps on each edge, limited to accounts the user may see | Users see only nodes they are assigned to or masked placeholders (ReBAC test) | N | FR-14 |
| FR-NET-04 | Network findings feed the triage features and the grounded drafts like any other finding | A draft citing a network finding passes the grounding gate; a fabricated edge fails it | N | FR-05 |

## 6. Non-functional requirements

Targets marked "proposed" are engineering proposals to confirm with the bank's operations and compliance teams before the MVP-1 exit.

| ID | Area | Requirement |
| --- | --- | --- |
| NFR-01 | Performance | API p95: reads under 300 ms, writes under 800 ms (proposed, at 50 concurrent investigators). Ledger views under 1 s on the seeded data and under 2 s on 10 million rows |
| NFR-02 | Drafting time | SAR draft end to end p95 under 3 minutes on either provider; fallback labelled |
| NFR-03 | Throughput | Batch ingestion of 1 million transactions in under 2 hours; alerts produced within 15 minutes of batch close (proposed) |
| NFR-04 | Availability | 99.5% monthly for the investigation API at MVP-1; 99.9% at MVP-3 (proposed) |
| NFR-05 | Recovery | RPO 15 minutes; RTO 4 hours; restore drill each quarter |
| NFR-06 | Retention | SAR and audit records 5 years by default, configurable per jurisdiction; KYC per local rule; legal hold overrides |
| NFR-07 | Privacy | No raw card, account, identity or narrative text in logs, spans, errors or prompts. Errors name the field, never the value. Data minimised; erasure honoured |
| NFR-08 | Security | OWASP ASVS Level 2 controls; no open critical or high findings at release; TLS 1.2 minimum (1.3 preferred) inside and outside the cluster |
| NFR-09 | Accessibility | WCAG 2.1 AA for every screen (checked by automated axe tests and manual review) |
| NFR-10 | Observability | 100% of model calls traced; SLO dashboards for availability, drafting time and failover rate |
| NFR-11 | Maintainability | Module boundaries enforced by a build check; backend line coverage 85% or more on core modules; frontend 70% or more |
| NFR-12 | Scalability | 50 concurrent investigators at MVP-1; 500 across tenants at MVP-3 |
| NFR-13 | Cost control | Token budget per tenant and per case; cost dashboard by provider |
| NFR-14 | Internationalisation | Timestamps stored in UTC and shown in the user's time zone; dates and amounts formatted by locale (INR with lakh and crore grouping for the India profile) |
| NFR-15 | Portability | One release package (images, Helm chart, and a Compose variant for small single-node installs) installs in a customer VPC or data centre without code change, including an air-gapped mode with local models only |
| NFR-16 | Triage performance | Scoring adds under 200 ms per alert in the request path and scores a batch of 100,000 alerts in under 15 minutes (proposed) |

## 7. Data requirements

| Class | Examples | Storage rule |
| --- | --- | --- |
| C0 Public or synthetic | Demo data, documentation, public regulatory guidance corpus and its embeddings | Anywhere |
| C1 Internal | Rule definitions, thresholds, list metadata | Encrypted at rest; no restriction on logs |
| C2 Confidential | Tokenized account references, transaction amounts and times, alerts, findings | Encrypted; tenant-scoped; never in logs |
| C3 Restricted | Customer name, address, masked mobile, SAR narratives, screening hits, KYC attestations, audit trail | Encrypted; field-level access checks; excluded from logs and prompts unless masked; erasable |

**Never stored or processed:** payment card numbers in clear text, IBAN, Aadhaar, PAN-card, SSN, passport and licence numbers. Card and account identifiers are tokenized at ingestion. Identity documents are checked by an external vendor (ADR-006).

## 8. Integrations

| Direction | System | Mechanism | MVP |
| --- | --- | --- | --- |
| In | Existing transaction monitoring and screening tools (alerts) | Alert file or REST in the published alert schema, with a mapping per source (FR-TRI-01) | 1 |
| In | Transaction monitoring or core banking | Batch file (CSV or Parquet) via object store drop; REST event push | 1 |
| In | Public guidance corpus | Files loaded by an admin job with source, licence and digest; embedded locally | 1 |
| In | Sanctions and PEP lists | Vendor feed or uploaded file with checksum; a licensed provider is an open decision | 1 |
| In | KYC document vendor | Signed webhook carrying attestation only | 2 |
| In | Identity provider | OIDC (authorization code with PKCE) | 0 |
| Out | Claude API (approved route per customer, ADR-008) | Via AI gateway only; absent in self-hosted-primary deployments | 1 |
| Out | Self-hosted fallback model | Via AI gateway only | 1 |
| Out | OpenTelemetry collector and SIEM | OTLP; no prompt text | 0 |
| Out | Jira or ServiceNow | One-way ticket creation | 3 |
| Out | Regulatory export | File download for a human; no transmission | 3 |

## 9. Guardrail summary

All 24 controls are kept. The mapping to production components is in `ARCHITECTURE.md` section 7. Each control has at least one automated test (`TEST_STRATEGY.md`). The guardrail registry is the single source of truth.

## 10. Compliance notes

These are engineering interpretations, not legal advice. Compliance must confirm them before production use.

- **RBI FREE-AI and PCI-DSS:** no card data in prompts, logs or exports; a human approves every account action.
- **DPDP and GDPR:** data minimisation, masked mobile, erasure with legal-hold check, purpose limitation per tenant.
- **EU AI Act:** AI label on every generated text; the decision stays with the officer.
- **FinCEN and FIU-IND typologies:** structuring, smurfing, mule and round-tripping as the scoring vocabulary.
- **India first (PMLA, FIU-IND, RBI):** reporting thresholds, STR and CTR formats (goAML) and record-keeping periods come from the India jurisdiction profile; Compliance confirms each value before use. Data stays in the customer's environment; the model route is chosen per customer (ADR-008).
- **Triage model:** treated as a model under model-risk management from MVP-1: validation before use, reason codes, monitoring for drift. It orders work and never decides an outcome.
- **Model risk (SR 11-7 style):** model and prompt inventory, validation before activation, ongoing monitoring (MVP-3).

## 11. Out of scope

- Automatic SAR filing or transmission to any regulator.
- Automatic account freezes or any action on a customer account.
- Storing or matching government ID numbers.
- Retrieving ledger facts (transactions, amounts, timestamps) by embedding similarity.
- Free-form question answering over the corpus (a later option, after FR-RAG-08 results).
- Indexing C3 data (prior SARs, case notes, adverse media) before MVP-3 (FR-RAG-10).
- Real-time card authorisation decisions (this is an after-the-fact investigation product).
- Automatic closure or suppression of alerts by the triage score.
- Replacing the institution's transaction monitoring system (the Starter Rules pack is for institutions that have none).
- A customer-facing portal.
- Multi-region active-active (DR is active-passive at MVP-3; see `DEPLOYMENT.md`).

## 12. Open decisions

| Item | Where it is tracked |
| --- | --- |
| Deployment platform | ADR-005: product packaging decided (portable package in the customer's environment); our own demo, CI and internal-pilot environment still open |
| Model hosting per customer | ADR-008 (proposed); approved Claude routes for Indian customers to confirm with procurement and legal |
| Triage training labels | Synthetic labels until the design partner; partner's masked dispositions inside their environment |
| Design partner for the external pilot | Open; after the internal pilot |
| India profile values (thresholds, STR/CTR fields, retention) | Open; needs Compliance |
| Job queue | ADR-004 accepted 2026-12-18 (Celery on Redis with outbox) |
| Identity provider product | Open; needs the bank's choice |
| KYC document attestation vendor | Open; needs procurement |
| Licensed sanctions and PEP list provider | Open; needs procurement |
| Retention periods per jurisdiction | Open; needs Compliance |
| Face-match threshold calibration data | Open; needs a licensed dataset |
| ZDR header name for the model provider | Open; confirm with provider |
| Embedding model (proposed `BAAI/bge-small-en-v1.5`, MIT; alternative `all-MiniLM-L6-v2`, Apache 2.0) | Open; confirm licence, and fetch weights by hand like the other models; new ADR |
| Guidance corpus content and owner; recall@k target | Open; needs Compliance |
| Reranker and chunking strategy | Open; decide from the FR-RAG-08 evaluation |

## 13. Traceability to the capstone

| Capstone requirement (`docs/PRD.md` v1.1) | Production requirement(s) |
| --- | --- |
| FR-01 Ledger features | FR-ING-01, FR-DET-01 |
| FR-02 Typology flags | FR-DET-01, FR-DET-02 |
| FR-03 Sanctions fuzzy match | FR-SCR-01, FR-SCR-02 |
| FR-04 Masking | FR-ING-03, FR-AI-07 |
| FR-05 5Ws SAR, grounded | FR-SAR-01, FR-SAR-02, FR-SAR-06, FR-AI-05 |
| FR-06 HITL | FR-SAR-05, FR-SAR-07, FR-CASE-07, FR-SEC-02 |
| FR-07 Claude to Ollama failover | FR-AI-01, FR-AI-08 |
| FR-08 Review UI | FR-CASE-02, FR-SAR-04, FR-SEC-01 (React UI) |
| FR-09 Audit span | FR-AUD-01, FR-AUD-02, FR-AUD-04 |
| FR-10 Three-agent pipeline | FR-SAR-03 (asynchronous) |
| FR-11 KYC screening | FR-KYC-01 to FR-KYC-03, FR-KYC-06, FR-KYC-08 |
| FR-12 Image screening | FR-KYC-04 |
| FR-13 Guardrail status view | FR-AI-02, FR-ADM-05 (platform view) |
| FR-14 Account assignment | FR-CASE-03, FR-SEC-03 |

## 14. Acceptance for the production release

A production release is ready when:
1. Every MVP exit criterion in section 4 has evidence attached to the release record.
2. The release gates in `TEST_STRATEGY.md` pass in the staging environment.
3. The open decisions in section 12 that the MVP depends on are closed or accepted in writing.
4. The Compliance Officer and the Model Risk owner sign the release record.
