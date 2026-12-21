# SentinelTrace Production Roadmap

Version 2.1 · 2026-12-18 (re-planned from `PRODUCT_PLAN.md`: copilot-first MVP-1, internal pilot, MVP-N network intelligence) · Earlier: 2.0 of 2026-12-16 · Companion to `PRD_v2.md`.

Written for: the project sponsor, delivery leads and the team.

Estimates assume a team of about 8 people (listed in section 3; the data scientist joins at MVP-1) working in 2-week sprints. They are planning estimates, to be re-baselined after MVP-0.

## 1. Timeline

| Phase | Sprints | Calendar weeks | Cumulative | Main outcome |
| --- | --- | --- | --- | --- |
| MVP-0 Foundation finish | 2 | 4 | Weeks 1 to 4 | Real sign-in (OIDC through the BFF), PostgreSQL run, worker process, portable release package, one running environment. S0.1 to S0.3 are already done (see `docs/PROGRESS.md`) |
| MVP-1 Investigation copilot | 5 | 10 | Weeks 5 to 14 | Alert intake, cases, triage with reason codes, entity 360, closure notes and SARs, QA sampling, outcome metrics, India profile |
| Internal pilot | 2 | 4 | Weeks 15 to 18 | UST analysts as a mock compliance team on synthetic Indian data; workflow, grounding and usability report |
| MVP-N Network intelligence, with external pilot | 5 | 10 | Weeks 19 to 28 | Mule-ring and pass-through detection; in parallel, one Indian bank or NBFC pilots MVP-1 in its own environment |
| MVP-2 KYC lifecycle and Screening+ | 3 | 6 | Weeks 29 to 34 | Onboarding, risk rating, periodic and event-driven review, explainable hit discounting (backend largely built) |
| MVP-3 Reporting, scale, governance | 4 | 8 | Weeks 35 to 42 | goAML then BSA export packages, model and prompt registry, tenant isolation, connectors |

Total: about 42 weeks to the full scope. The first install at a real institution is the external pilot from week 19, inside the institution's environment and only after the pre-production readiness list (`DEPLOYMENT.md` section 13).

**Re-baseline after MVP-0.** MVP-1 is the largest phase: the ingestion, detection and cases modules are still empty, and triage, closure notes and metrics are new. If it does not fit, cut SAR-flow polish and entity 360 detail before cutting outcome metrics or the triage validation pack, because the pilot cannot run without them.

**What each pilot can prove.** The internal pilot runs on synthetic data, so it proves workflow, grounding and usability only. Triage accuracy and time-saved claims come from the external pilot.

## 2. Sprint plan

### MVP-0 Foundation finish (weeks 1 to 4)

| Sprint | Scope | Exit |
| --- | --- | --- |
| S0.1 to S0.3 | Done: backend skeleton, CI gates, guardrail registry, persistence schema v1, React shell, audit writer, telemetry, rate limiter, breaker, SAR and KYC modules, composition root | See `docs/PROGRESS.md` |
| S0.4 | OIDC sign-in through the BFF with an `HttpOnly` cookie and CSRF; PostgreSQL run of all migrations; idle timeout; CI running on GitHub | A real user signs in against a non-production IdP; migrations pass on PostgreSQL |
| S0.5 | Celery worker, outbox relay and reaper (ADR-004, accepted); release package: images, Helm chart and Compose variant (ADR-005); install in one environment from CI; masking capture suite on the new stack | Restart keeps data; install from the package alone; 0 leaks |

### MVP-1 Investigation copilot (weeks 5 to 14)

| Sprint | Scope | Exit |
| --- | --- | --- |
| S1.1 | Synthetic data generator, India and US (FR-OUT-04); published alert schema and intake adapter (FR-TRI-01); ingestion with tokenization, quarantine and lineage; jurisdiction profile with India first (FR-ADM-06) | Generator output loads through the contract; a mapped external alert file loads |
| S1.2 | Starter Rules (port of the prototype typologies, versioned, four-eyes activation); alert dedupe; cases module with states, assignment, ReBAC and SLA; alert queue screen | ACC-9042 golden test passes; ReBAC negative tests pass |
| S1.3 | Triage model v1 with reason codes and model governance (FR-TRI-02, FR-TRI-06); entity 360 (FR-TRI-04); screening with list versions and dispositions | Every alert has a score and reasons; no external call during scoring |
| S1.4 | Closure-note drafting (FR-TRI-03); SAR drafting on the real ledger reader; grounding per jurisdiction profile; approval, internal filing, export; QA sampling (FR-TRI-05) | 0 fabricated values across both golden sets; four-eyes and HITL tests pass |
| S1.5 | Outcome dashboard and pilot comparison mode (FR-OUT-01 to FR-OUT-03); auditor search; retention and legal hold; triage validation pack; hardening; UAT script for the internal pilot | Metrics match audit sample; validation pack signed; G4 for MVP-1 |

### Internal pilot (weeks 15 to 18)

| Sprint | Scope | Exit |
| --- | --- | --- |
| SP.1 | Install from the release package in a UST environment; seed a large synthetic Indian dataset; train analysts; run copilot and baseline groups on the same alerts | Both groups complete their case sets |
| SP.2 | Measure with FR-OUT-02; collect usability findings; fix blocking issues; write the pilot report and the demo script for prospective partners | Pilot report states what was and was not proven |

### MVP-N Network intelligence, with external pilot (weeks 19 to 28)

| Sprint | Scope | Exit |
| --- | --- | --- |
| SN.1 | Graph model and incremental build per batch (FR-NET-01); synthetic mule-ring sets in the generator | Rebuild and incremental give the same graph |
| SN.2 | Network typologies as versioned rules (FR-NET-02) | Synthetic rings found at the agreed recall |
| SN.3 | Network view in the case with ReBAC (FR-NET-03) | Users see only assigned nodes or masked placeholders |
| SN.4 | Network findings into triage features and grounded drafts (FR-NET-04) | Draft with a network finding passes grounding; fabricated edge fails |
| SN.5 | Performance at MVP-1 sizing; hardening; G4 for MVP-N | Batch window met |
| In parallel | External pilot: install in the partner's environment, map their alert export, retrain triage on their masked dispositions inside their environment, run copilot and baseline groups, write ROI note and model validation pack | Partner-signed pilot report |

### MVP-2 KYC lifecycle and Screening+ (weeks 29 to 34)

| Sprint | Scope | Exit |
| --- | --- | --- |
| S2.1 | Wire the existing KYC backend to real sign-in; KYC detail and decision screens; explainable hit discounting (FR-SCR-06) | KYC regression set matches the prototype |
| S2.2 | Vendor attestation webhook; risk rating; high-risk four-eyes; erasure with legal hold | Webhook signature tests pass; rating reproducible |
| S2.3 | Re-screen on list change; periodic and event-driven review (FR-KYC-09); face triage calibration; adverse-media connector (off by default) | Re-screen within 1 hour; calibration report approved |

### MVP-3 Reporting, scale, governance (weeks 35 to 42)

| Sprint | Scope | Exit |
| --- | --- | --- |
| S3.1 | Model and prompt registry with approvals (extends FR-TRI-06 to prompts and LLMs); evaluation reports in CI; rule backtesting | Unapproved version cannot be routed |
| S3.2 | Tenant isolation with row-level security; cross-tenant suite; per-tenant budgets | Cross-tenant suite passes |
| S3.3 | goAML export packages first, then FinCEN BSA XML, validated against schemas; scheduled reports | Packages validate |
| S3.4 | Jira and ServiceNow one-way connectors; audit case export; performance and DR rehearsal at scale | Connector tests pass; DR drill passed; G4 for MVP-3 |

## 3. Team and ownership

The capstone team's ownership (PRD section 13) is extended to the production roles. Names are assigned by the project sponsor.

| Role | Count | Owns |
| --- | --- | --- |
| Tech lead and architect | 1 | `ARCHITECTURE.md`, ADRs, module rules, `ai_gateway` design |
| Backend engineers | 2 | `ingestion`, `detection`, `screening`, `cases`, `sar`, `kyc` modules |
| AI and guardrails engineer | 1 | `ai_gateway`, guardrail registry and probe sets, evaluation harness |
| Frontend engineer | 1 | `frontend/`, accessibility, design system |
| Platform and DevOps engineer | 1 | `deploy/`, CI/CD, observability, backup and DR |
| QA and test automation engineer | 1 | `tests/`, traceability map, E2E, performance and security test runs |
| Data scientist (from S1.1) | 1 | Synthetic data generator, triage model, validation pack, network typologies |
| Compliance and domain lead (part-time) | 0.5 | Rules, thresholds, UAT, change approvals, retention decisions |

The compliance and domain lead is a named, part-time role. It is on the critical path for MVP-1 UAT and for every approval listed in `DEPLOYMENT.md`.

## 4. Milestones and gates

| Milestone | Week | Gate | Evidence |
| --- | --- | --- | --- |
| M0 Foundation ready | 4 | G3 for MVP-0 | Real sign-in, PostgreSQL, masking suite, install from the release package |
| M1 Copilot demo | 10 | Mid-MVP-1 review | Alert to scored queue to closure note on synthetic data |
| M2 MVP-1 release | 14 | G4 plus UAT and triage validation pack | Test report, UAT record, signed validation pack |
| M3 Internal pilot report | 18 | Sponsor review | Pilot report, demo script, go or no-go for approaching partners |
| M4 MVP-N release and external pilot report | 28 | G4 plus partner sign-off | Network test report; partner pilot report with ROI note |
| M5 MVP-2 release | 34 | G4 plus face-calibration report | Calibration report and vendor contract |
| M6 MVP-3 release | 42 | G4 plus Model Risk sign-off and DR drill | Model registry and DR drill record |

## 5. Dependencies

| Dependency | Needed by | Owner | Status |
| --- | --- | --- | --- |
| OIDC identity provider (non-production) | S0.1 | Client IT | Open |
| Production identity provider | M2 | Client IT and security | Open |
| Our own environment for demos, CI and the internal pilot (ADR-005; packaging decided) | S0.5 | Sponsor with platform lead | Open |
| Model provider contract and data-retention terms | S0.3 | Procurement and legal | Open |
| ZDR header name confirmed | S1.4 | Model provider | Open (PRD_v2 section 12) |
| Sanctions and PEP list provider (licensed) | S1.3 | Compliance and procurement | Open |
| KYC document vendor | S2.2 | Procurement and Compliance | Open |
| Face-match calibration dataset (licensed) | S2.3 | Model Risk | Open |
| Retention periods per jurisdiction | S1.4 | Compliance and legal | Open |
| Penetration test provider | M2 | Security | Open |
| DPIA approval | Before first real-data use | DPO | Open |
| India profile values (thresholds, STR/CTR fields, retention) | S1.1 | Compliance and domain lead | Open |
| Approved Claude route for Indian customers, or self-hosted-primary acceptance (ADR-008) | S1.4 | Procurement and legal | Open |
| GPU sizing for self-hosted-primary installs | S0.5 | Platform lead | Open |
| External design partner | Week 18 | Sponsor and UST account teams | Open |

## 6. Risk register

| Risk | Likelihood | Impact | Mitigation | Owner |
| --- | --- | --- | --- | --- |
| Platform decision made late and delays staging | Medium | High | Decide at the start of MVP-1 sprint 1; the platform adapter layer keeps code neutral | Sponsor |
| Model latency leaves a thin margin against the 3-minute target | High | Medium | Async drafting; fallback warm; per-provider concurrency; measure in S1.4 | AI engineer |
| Fallback model quality is weaker | High | Medium | Strict groundedness; reviewer rubric; plainer prose accepted for fallback label | AI engineer |
| Vendor attestation delays MVP-2 | Medium | Medium | Start procurement in MVP-1; interface and fake allow development to continue | Sponsor |
| Face matching bias or low accuracy | High | High | Triage only; calibrated threshold; Model Risk approval; no automatic decision | Model Risk |
| Migration from in-memory stores loses or corrupts data | Low | High | Golden tests per module; migration rehearsal on staging copies of synthetic data | Tech lead |
| Team capacity (compliance lead at 0.5) slows UAT | Medium | Medium | Scripted UAT journeys prepared by QA; compliance time booked in advance | Sponsor |
| Guardrail coverage gaps found late | Medium | High | Traceability map from S0.2; guardrail tests in every PR | QA |
| Audit chain performance under load | Low | Medium | Batch chain writes per transaction; load test in S3.4; measure in S1.4 | Backend |
| Triage score seen as the AI deciding | Medium | High | Orders the queue only; never closes; reason codes; Model Risk sign-off before live use | Data scientist |
| Synthetic pilot results oversold | Medium | High | Internal pilot report states what synthetic data cannot prove; ROI claims only from the partner pilot | Sponsor |
| MVP-1 too large for 10 weeks | High | Medium | Re-baseline after MVP-0; cut polish before metrics and validation | Tech lead |
| Partner alert export is hard to map | Medium | Medium | Published alert schema and per-source mapping; services team builds mappings | Backend |
| Self-hosted-primary draft quality too low | Medium | Medium | Same grounding gate; evaluate on the golden sets before each such install; plainer prose accepted | AI engineer |
| Scope creep into regulator submission | Medium | High | Out of scope in PRD_v2; export is file-only; policy review at each milestone | Sponsor |

## 7. Open decisions

| Decision | Recommendation | Needed by |
| --- | --- | --- |
| Deployment platform (ADR-005) | Product packaging decided (portable package in the customer's environment). Choose our own demo, CI and internal-pilot environment on the ADR-005 criteria | S0.5 |
| Model hosting per customer (ADR-008) | Accept as proposed; confirm the approved Claude routes | S1.4 |
| Job queue (ADR-004) | Accepted 2026-12-18: Celery on Redis with the Postgres outbox; short spike on its open verify items | Done |
| Identity provider | Use the bank's existing OIDC provider | MVP-0 sprint 1 |
| Frontend UI kit (MUI or shadcn/ui) | Decide in MVP-0 sprint 1 with the accessibility check | MVP-0 sprint 1 |
| Retention periods | Confirm the 5-year default | MVP-1 sprint 3 |
| Model provider route (direct, Foundry or Bedrock) | Decide on data-residency and contract terms | MVP-0 sprint 3 |

## 8. Definition of done (per story)

- Code reviewed by one engineer who does not own the module, with the module owner for changes to the guardrails or the authorization policy.
- Tests written and passing at the gate stage the story touches; the traceability map updated.
- No new configuration secret outside the secrets model.
- Logs, traces and metrics checked against the field allowlist.
- Documentation updated: the PRD requirement, the API contract, and any ADR affected.
- Accessibility check passed for any changed screen.

## 9. Post-MVP options (not planned)

- A second region in active-active.
- Customer-facing portal.
- Real-time transaction scoring at authorization.
- Cedar policy engine in place of the in-code policy module (if policy volume grows).
- Document OCR (excluded by the ID-number rule; only with an approved exception).
