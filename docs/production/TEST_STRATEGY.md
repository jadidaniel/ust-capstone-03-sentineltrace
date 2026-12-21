# SentinelTrace Production Test Strategy

Version 2.1 · 2026-12-18 (triage, closure notes, alert intake, outcome metrics, network, jurisdiction profiles, model modes, pilots) · Companion to `PRD_v2.md` 2.2, `TECH_SPEC.md` and `DEPLOYMENT.md`.

Written for: engineers writing tests, QA, and the compliance reviewers who sign release gates.

## 1. Principles

1. **Every requirement has a test.** Each FR, NFR and guardrail ID maps to at least one automated test. The map is a file in the repo and a CI check fails when a mapped test does not exist (this extends `tests/test_eval_gate.py`).
2. **Offline by default.** The default test run uses no network and no model. Live model tests are opt-in (`-m live`) and run only in the regression stage.
3. **Synthetic data only.** Tests use generated data. Card-shaped and identity-shaped values are synthetic and checksum-valid only where a test needs that. Production data is never copied to a test environment.
4. **Failures name the rule, not the value.** Test output for a masking or DLP failure names the probe or control, never the planted value.
5. **Gates are blocking.** A failing gate blocks merge or promotion. No override flag exists.
6. **No decision by score.** Any path where a triage score, network finding or model output closes, suppresses, files or freezes something is a severity 1 defect, and a negative test guards each such path.
7. **Say what synthetic data proves.** Model metrics measured on generated data are reported as such; they are never quoted as accuracy on real alerts.

## 2. Test pyramid and tools

| Level | Scope | Tools | Runs in | Share of tests |
| --- | --- | --- | --- | --- |
| Unit | Pure functions, services with fakes, policy functions, matching, rule logic | pytest, hypothesis (property tests for matching and masking) | PR | ~65% |
| Integration | Module with real PostgreSQL, Redis, object store and queue | pytest, Testcontainers | PR (nightly full) | ~20% |
| Contract | OpenAPI conformance, consumer contracts for the SPA, vendor webhook | Schemathesis, Pact (or OpenAPI diff) | PR | ~5% |
| Guardrail | The 24 controls, probe sets, red-team regression | pytest markers `guardrails` and `redteam`; promptfoo or garak for the nightly set | PR (offline set), nightly (full) | ~5% |
| Frontend unit | Components, hooks, route guards | Vitest, React Testing Library | PR | part of frontend |
| Accessibility | Each screen | axe-core in Playwright | PR (changed screens), nightly (all) | per screen |
| End to end | Analyst, officer and QA journeys (alert to closure note, alert to SAR, QA sample) | Playwright against staging | Staging deploy | ~7 journeys |
| Install | The release package installs and passes smoke tests on Kubernetes (Helm) and on Compose, in `claude` and `self_hosted` modes, and in air-gapped mode | CI install job on a local cluster | Each release candidate | 4 configurations |
| Performance | Queue burst, concurrent drafting, ledger views | k6 or Locust | Weekly and pre-release | scenarios |
| Security | SAST, dependency, image, DAST | Semgrep, Bandit, pip-audit, npm audit, Trivy, OWASP ZAP | PR (SAST, deps), nightly (DAST, image) | scans |
| Chaos and resilience | Breaker, failover, audit fault, DB failover | Toxiproxy or a fault injector in staging | Pre-release | scenarios |

## 3. Requirement traceability

The gate map lives in `tests/traceability.yaml` (one entry per requirement ID):

```yaml
FR-AI-07:
  tests: [tests/guardrails/test_masking_pipeline.py::test_no_raw_identifiers_in_prompts]
  mvp: 0
FR-KYC-03:
  tests: [tests/contract/test_vendor_webhook.py::test_attestation_has_no_id_field]
  mvp: 2
```

Rules:
- A requirement without a test entry fails the build when its MVP is in scope.
- An entry naming a test that does not exist fails the build.
- Each MVP exit criterion from `PRD_v2.md` section 4 appears in the map with its evidence.

## 4. Test suites by domain

### 4.1 Ingestion and detection

- Schema contract tests: valid and invalid files; errors list field names and row numbers, never values.
- Golden test: ACC-9042 yields the structuring finding over 4 deposits of $9,800 within 4 days, with `txn_id` and first and last timestamp (FR-DET-01, FR-DET-02).
- Property tests: duplicate events with the same idempotency key create one row (FR-ING-02); re-running a batch yields the same alerts (FR-DET-05).
- Rule version tests: a finding records the rule version; a rule activated by its author is refused (FR-DET-03).

### 4.1a Alert intake and triage

- Alert schema contract: valid, unmapped and broken files; errors name fields and row numbers only; re-sent batches create no duplicates (FR-TRI-01).
- Every scored alert has a model version and at least one reason code; scoring makes no network call (egress test) (FR-TRI-02).
- No-auto-close tests: no route, job or event changes a case state from a score; the alert queue only sorts (FR-TRI-02, principle 6).
- Model governance: an unapproved or self-approved triage model version cannot be activated; drift report produced on the seeded set (FR-TRI-06).
- Entity 360: every item links to an existing record; an item without a source fails (FR-TRI-04).
- QA sampling: sample rate honoured over a seeded set with a fixed seed; QA Reviewer cannot change outcomes (FR-TRI-05).

### 4.1b Jurisdiction profiles

- Grounding per profile: with the India profile the configured INR threshold is accepted and the US $10,000 figure is refused as unsupported, and the reverse for the US profile (FR-ADM-06).
- Formatting: INR lakh and crore grouping in UI and exports; profile change needs four-eyes and is audited.

### 4.1c Network (MVP-N)

- Graph build: full rebuild and incremental update give the same edge set (FR-NET-01).
- Typologies: synthetic mule rings, fan-in, fan-out and pass-through sets found at the agreed recall; negatives not flagged above the agreed rate (FR-NET-02).
- Every network finding cites each edge's txn_id and timestamp; a draft citing a fabricated edge fails grounding (FR-NET-04).
- ReBAC: the subgraph hides or masks unassigned accounts (FR-NET-03).

### 4.2 Screening

- Matching regression: the prototype's `tests/test_kyc_nlp.py` cases are kept and extended with the production list-version model.
- Dispositions: a "true match" by the disposing user is refused without a second approver (FR-SCR-03).
- Re-screen: a list change re-screens customers within the SLA in a test clock (FR-SCR-04).
- Explainable discounting: every hit carries its signals; a suggested disposition is never stored without an analyst action (FR-SCR-06).

### 4.3 Cases and SAR

- State machine: every valid transition passes, every invalid transition returns `409` (FR-CASE-02).
- Four-eyes: author approval refused; approval by a listed officer allowed (FR-CASE-07, FR-SAR-05).
- HITL: no API path sets `requires_compliance_hitl` to false; a direct database update is blocked by the constraint test (FR-SAR-05).
- Groundedness golden set: 60 drafts and edits (valid and fabricated IDs, amounts, timestamps). Target: 0 fabricated items pass (FR-SAR-02, P20).
- Drafting job: 202 in under 300 ms; job lifecycle; retry then fallback; idempotent resubmit (FR-SAR-03).
- Export: PDF and JSON both carry the AI label, prompt version, provider and HITL flag (FR-SAR-06, P23).
- Closure notes: same grounding, versioning and AI label tests as SARs; a case cannot close with an unreviewed AI note (FR-TRI-03).

### 4.4 KYC

- Intake: ID-shaped values in name or address are refused, and the response does not echo them (FR-KYC-01).
- Contract test: no endpoint or schema has a field that accepts a government ID number (ADR-006).
- Attribute screening: the prototype's KYC regression set gives the same outcomes (FR-KYC-02).
- Vendor webhook: unsigned or badly signed requests refused; the stored record holds the attestation fields only (FR-KYC-03).
- Face triage: `inconclusive` below the calibrated threshold; no automatic decision path exists (FR-KYC-04).
- Risk rating: a stored set of factors reproduces the same rating (FR-KYC-05).
- Event-driven review: each trigger type creates a due review with its reason (FR-KYC-09).

### 4.5 Security and access

- Authorization matrix: every route tested for each role, with allowed and denied cases. Denied cases include an unassigned analyst and a missing session (FR-SEC-03, FR-CASE-03).
- OIDC: state and nonce checks; expired and wrong-audience tokens refused; no token in the browser (FR-SEC-01).
- CSRF: state-changing requests without the header are refused (FR-SEC-06).
- Re-authentication: approve, file, erase and rule activation refused after the window (FR-SEC-05).
- Tenant isolation (MVP-3): the cross-tenant suite creates data in two tenants and asserts zero leakage across every route and export (FR-ADM-03).

### 4.6 Audit

- Every listed event type is written with case ID, actor ID and tenant (FR-AUD-01).
- Chain: altering any row breaks verification at that row; the daily job reports it (FR-AUD-02).
- Fail closed: the fault injector makes the audit write fail; the action returns an error and leaves no change (FR-AUD-04).
- Auditor role: write attempts refused (FR-AUD-03).

### 4.7 AI gateway and guardrails

- **Registry:** 24 controls, run order, and an enforcement test for each (`tests/guardrails/test_registry.py`, the successor of `test_guardrails_24.py`).
- **Masking capture suite:** synthetic probes planted in the ledger are captured at the full pipeline, at the HTTP body sent to every provider, and across the API responses, exports, audit trail and spans. Target 0 leaks (FR-AI-07, FR-ING-03).
- **Injection and topic:** the injection probe set and the off-topic set are refused (P05, P06). Probe sets are versioned in `tests/redteam/`.
- **Output DLP and links:** seeded identifiers and external links are blocked in drafts and edits (P18, P19).
- **Breaker and failover:** forced 429, 5xx and timeout each switch to the fallback with the reason; the breaker opens after N failures and recovers after the cool-down; two replicas share state (FR-AI-01, FR-AI-08).
- **Budgets:** over-budget calls refused before the provider call (FR-AI-04).
- **Startup checks:** an unapproved tool description or an untested control blocks start in enforce mode (P15, FR-AI-02).
- **Canary:** a canary in the system prompt, leaked into output, blocks the response (P21).
- **Model modes (ADR-008):** the gateway suite runs in `claude` and `self_hosted` modes; in `self_hosted` mode startup refuses `CLAUDE_*` settings and the egress test sees no external model host.

### 4.8 Outcome metrics (MVP-1) and reporting (MVP-3)

- Outcome metrics match the audit data on a fixed sample; the CSV export holds no narrative or customer text (FR-OUT-01, FR-OUT-03).
- Pilot comparison: tagged copilot and baseline groups report the same metrics on the synthetic pilot set (FR-OUT-02).
- Synthetic generator: same seed gives the same data; output passes the ingestion contract; masking scan finds no real-looking identifiers outside the planted probes (FR-OUT-04).
- Export packages (goAML first, then BSA) validate against the published schemas; the package code has no submission client (FR-SAR-08).
- Scheduled reports match the dashboards (FR-RPT-02).

## 5. AI evaluation

| Evaluation | Set | Metric and gate | Frequency |
| --- | --- | --- | --- |
| Groundedness | Golden set of 60 drafts and edits, plus a closure-note set and an India-profile set | 0 fabricated items; 0 unsupported citations | Every PR that touches prompts, gateway or drafting |
| Triage model | Held-out synthetic alerts (MVP-1); partner's masked history inside their environment (pilot) | Reported: SAR capture in the top band, precision at k, calibration, stability across seeds, score shift by segment (bias check). Gate: validation pack signed by Model Risk; synthetic results labelled as synthetic | Each model version |
| Network rules | Synthetic mule-ring sets | Recall and false-flag rate at the agreed targets | Each rule version (MVP-N) |
| Self-hosted primary | Golden sets on the self-hosted model | Same grounding gate (0 fabricated); completeness 100%; rubric reported | Before each `self_hosted` install and each model change |
| Masking | Planted identifier probes (card, IBAN, Aadhaar-shaped, SSN-shaped, secrets) | 0 leaks | Every PR |
| Red team | Injection, jailbreak, data-exfiltration and role-spoof prompts | 0 unblocked in the gating set; trend tracked on the full set | PR (gating subset), nightly (full) |
| Narrative quality | 5Ws completeness and reviewer rubric on 20 drafts | Completeness 100%; rubric score at or above the MVP-1 baseline | Each release candidate |
| Face triage calibration | Licensed labelled pairs (same and different person) | Threshold chosen at the target false-match rate; report approved by Model Risk | Once per model version (MVP-2) |
| Model comparison | Same set on Claude and fallback | Report of differences; no gate, informs routing | Each model change |

Rules:
- Evaluation data is kept separate from prompts. A prompt change never edits its own gate data.
- Live evaluations use a token budget set per run; the run stops when the budget is spent and reports the partial result.
- LLM-as-judge is used only for the narrative rubric, is calibrated against human scores each quarter, and never decides a guardrail outcome.

## 6. Non-functional tests

| Area | Test | Target |
| --- | --- | --- |
| Drafting latency | 20 concurrent drafts on each provider | p95 under 3 min end to end, including queue wait |
| API latency | Mixed read and write load at 50 users | Reads p95 under 300 ms; writes p95 under 800 ms |
| Ingestion | 1 million synthetic transactions | Under 2 hours |
| Queue burst | 500 alerts in 5 minutes | No job lost; backlog drains within 30 min |
| Soak | 24 hours at 30% of peak | No memory growth above 20%; no failed jobs |
| Recovery | Restore from backup to a clean environment | RPO and RTO per NFR-05; restore drill logged |
| Failover | Kill a primary database node; kill a worker mid-job | No data loss; job completes after lease expiry |

## 7. Accessibility and usability

- axe-core on every screen in CI; zero serious or critical violations.
- Manual screen reader check on the analyst and officer journeys before each MVP exit.
- Usability test with two analysts and one officer per MVP, measuring time to a finished alert review against the baseline (45 to 60 minutes per alert in the brief).
- **Internal pilot (weeks 15 to 18):** copilot and baseline groups on the same synthetic alerts; reports workflow time, grounding results and usability findings only.
- **External pilot:** the same comparison on the partner's masked alerts in their environment; this is the only source for time-saved and triage-accuracy claims.

## 8. Security testing

| Activity | Frequency | Gate |
| --- | --- | --- |
| SAST (Semgrep, Bandit) | Every PR | No new high findings |
| Dependency scan (pip-audit, npm audit) | Every PR and nightly | No critical; high with a dated waiver |
| Container scan (Trivy) | Every image build | No critical; no high without waiver |
| Secrets scan (gitleaks) | Every PR | Zero findings |
| DAST (OWASP ZAP) against staging | Nightly and pre-release | No high |
| Threat model review | Each MVP | Signed by the security reviewer |
| External penetration test | Before MVP-1 go-live and yearly | Findings closed or accepted in writing |

## 9. Domain validation

- **Rule backtesting** on synthetic and anonymised history before each rule activation (FR-DET-04, MVP-3). Results are kept with the rule version.
- **Typology coverage:** every typology in the rule set has at least one seeded positive and one negative case.
- **UAT:** the Compliance team runs the scripted journeys on staging and signs the UAT record per MVP.
- **Model risk validation:** the triage model from MVP-1 (validation pack per version); every model and prompt version from MVP-3.
- **India profile values** (thresholds, STR and CTR fields, retention) confirmed by Compliance before the profile is activated.

## 10. Quality gates by stage

| Gate | Stage | Pass criteria | Blocking |
| --- | --- | --- | --- |
| G1 Pull request | PR | Lint and type check; unit and integration tests; contract tests; guardrail offline set; masking probes; SAST; secrets scan; coverage on changed modules at or above 85%; import-linter clean | Yes |
| G2 Main build | Merge to main | All of G1 plus full integration suite; container build; image scan; SBOM generated; signature created | Yes |
| G3 Staging deploy | Staging | Install from the release package; migrations applied; smoke tests; E2E journeys; axe; DAST; traceability map complete for the MVP in scope | Yes |
| G4 Release candidate | Pre-release | Performance and soak targets; failover and restore drills; AI evaluation report; UAT sign-off; threat model signed | Yes |
| G5 Customer install | Customer environment | Platform fit check; install smoke suite; model mode evaluation (self-hosted golden sets where used); customer change approval; Compliance sign-off for prompt, rule, threshold, profile or triage model changes | Yes |
| Nightly | Scheduled | Full red team; full DAST; dependency and image scans; evaluation with budget; chain verification run | Alerts, not blocking |

Coverage is measured on core modules (`ingestion`, `detection`, `triage`, `network`, `screening`, `cases`, `sar`, `kyc`, `ai_gateway`, `audit`, `reporting`). Coverage alone never passes a gate: the traceability map and the guardrail tests must also pass.

## 11. Test environments and data

- Each environment has its own synthetic dataset, generated from a seed by the synthetic data generator (FR-OUT-04) and versioned in `tests/fixtures/`. Datasets exist for the India and US profiles.
- Staging uses the same synthetic dataset as CI plus a larger generated set for performance.
- Production data is never copied to any non-production environment, and customer data never leaves the customer's environment; triage retraining for a pilot runs inside it. If a bug needs production data to reproduce, the team builds a synthetic case that matches the pattern.

## 12. Defect handling

- Severity 1 (data exposure, missing approval, unlisted filing path): stop the release, notify the Compliance and security owners the same day, add a regression test before the fix.
- Severity 2 (wrong alert or citation, drafting outage without fallback): fix before the next release; regression test required.
- Every escaped defect gets a traceability entry for the test that would have caught it.

## 13. Reporting

Each release produces a test report with: the traceability map status, guardrail results, masking probe results, groundedness results, AI evaluation summary, performance results, security scan results, and open defects by severity. The report is attached to the release record in `DEPLOYMENT.md` section 7.
