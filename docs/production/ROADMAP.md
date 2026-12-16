# SentinelTrace Production Roadmap

Version 2.0 · 2026-12-16 · Companion to `PRD_v2.md`.

Written for: the project sponsor, delivery leads and the team.

Estimates assume a team of about 7 people (listed in section 3) working in 2-week sprints. They are planning estimates, to be re-baselined after MVP-0 sprint 1.

## 1. Timeline

| Phase | Sprints | Calendar weeks | Cumulative | Main outcome |
| --- | --- | --- | --- | --- |
| MVP-0 Foundation | 3 | 6 | Weeks 1 to 6 | Production base, SSO, persistence, CI/CD, guardrails on the new stack |
| MVP-1 Alert-to-SAR | 4 | 8 | Weeks 7 to 14 | Investigation workflow in production-like staging |
| MVP-2 KYC and review | 3 | 6 | Weeks 15 to 20 | Onboarding, risk rating, periodic review |
| MVP-3 Reporting, scale, governance | 4 | 8 | Weeks 21 to 28 | Export packages, MI, model governance, tenants, connectors |

Total: about 28 weeks to the full MVP-3 scope. The first production go-live for real data is planned at the end of MVP-1 (week 14), after the pre-production readiness list (`DEPLOYMENT.md` section 13). MVP-2 and MVP-3 follow as separate releases.

Overlap: the MVP-1 persistence and drafting work can start in MVP-0 sprint 3 once the module skeleton is stable. Real overlap is limited by the team, so the plan assumes it only for design work.

## 2. Sprint plan

### MVP-0 Foundation (weeks 1 to 6)

| Sprint | Scope | Exit |
| --- | --- | --- |
| S0.1 | Repository layout; backend skeleton; CI gates G1 and G2; settings and secrets model; OIDC integration in a non-production IdP; `identity` and `platform` modules | Sign-in works; CI runs on every PR |
| S0.2 | PostgreSQL schema v1 for identity, cases, drafts and audit; migrations; port prototype tests to the new skeleton; React shell with login and layout; `ai_gateway` with guardrail registry moved unchanged | Prototype tests pass on the new stack; the 24 controls are registered |
| S0.3 | Audit to PostgreSQL with fail-closed writes; OTel traces and metrics; Redis for limits and breaker; masking capture suite on the new pipeline; first deploy to non-production cluster from CI | Restart keeps data; masking suite shows 0 leaks; staging deploy from CI |

### MVP-1 Alert-to-SAR (weeks 7 to 14)

| Sprint | Scope | Exit |
| --- | --- | --- |
| S1.1 | Ingestion (batch and REST), schema contract, tokenization, quarantine, lineage | ACC seeded accounts load; quarantine report works |
| S1.2 | Detection rules as versions, findings with `rule_version`, alert dedupe, alert queue API and screen, rule activation with four-eyes | ACC-9042 structuring golden test passes |
| S1.3 | Screening with list versions and dispositions; case lifecycle, assignment, ReBAC, SLA, comments and attachments | Case state tests pass; ReBAC negative tests pass |
| S1.4 | Async SAR drafting with worker, gateway and fallback; versions and `If-Match`; approval and internal filing; PDF and JSON export; audit chain and auditor search; retention and legal hold | Drafting p95 under 3 min in staging; four-eyes and HITL tests pass; UAT starts |

### MVP-2 KYC and review (weeks 15 to 20)

| Sprint | Scope | Exit |
| --- | --- | --- |
| S2.1 | KYC intake and attribute screening (ported from prototype); ID-shape refusal; contract test for no ID field | KYC regression set matches the prototype |
| S2.2 | Vendor attestation webhook; risk rating; decisions with four-eyes for high risk; erasure with legal hold | Webhook signature tests pass; rating reproducible |
| S2.3 | Re-screen on list change; periodic review schedules; face triage calibration with the licensed dataset; adverse-media connector (off by default) | Re-screen within 1 hour; calibration report approved |

### MVP-3 Reporting, scale, governance (weeks 21 to 28)

| Sprint | Scope | Exit |
| --- | --- | --- |
| S3.1 | Model and prompt registry with approvals; evaluation reports in CI; rule backtesting | Unapproved version cannot be routed |
| S3.2 | Tenant isolation with row-level security; cross-tenant suite; per-tenant budgets | Cross-tenant suite passes |
| S3.3 | Regulatory export packages (FinCEN BSA XML, goAML) validated against schemas; MI dashboards; scheduled reports | Packages validate; dashboards match audit sample |
| S3.4 | Jira and ServiceNow one-way connectors; audit case export; performance and DR rehearsal at scale; go-live hardening | Connector tests pass; DR drill passed; G4 for MVP-3 |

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
| Compliance and domain lead (part-time) | 0.5 | Rules, thresholds, UAT, change approvals, retention decisions |

The compliance and domain lead is a named, part-time role. It is on the critical path for MVP-1 UAT and for every approval listed in `DEPLOYMENT.md`.

## 4. Milestones and gates

| Milestone | Week | Gate | Evidence |
| --- | --- | --- | --- |
| M0 Foundation ready | 6 | G3 for MVP-0 | Sign-in, persistence, masking suite, staging deploy |
| M1 Investigation pilot | 10 | Mid-MVP-1 review | Alert-to-draft works end to end on staging; fallback tested |
| M2 MVP-1 release | 14 | G4 plus UAT and threat model signed | Test report, UAT record, pen test findings closed |
| M3 MVP-2 release | 20 | G4 plus face-calibration report | As above, plus calibration report and vendor contract |
| M4 MVP-3 release | 28 | G4 plus Model Risk sign-off and DR drill | As above, plus model registry and DR drill record |

## 5. Dependencies

| Dependency | Needed by | Owner | Status |
| --- | --- | --- | --- |
| OIDC identity provider (non-production) | S0.1 | Client IT | Open |
| Production identity provider | M2 | Client IT and security | Open |
| Deployment platform decision (ADR-005) | Before S1.1 (staging) | Sponsor with platform lead | Open |
| Model provider contract and data-retention terms | S0.3 | Procurement and legal | Open |
| ZDR header name confirmed | S1.4 | Model provider | Open (PRD_v2 section 12) |
| Sanctions and PEP list provider (licensed) | S1.3 | Compliance and procurement | Open |
| KYC document vendor | S2.2 | Procurement and Compliance | Open |
| Face-match calibration dataset (licensed) | S2.3 | Model Risk | Open |
| Retention periods per jurisdiction | S1.4 | Compliance and legal | Open |
| Penetration test provider | M2 | Security | Open |
| DPIA approval | Before first real-data use | DPO | Open |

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
| Scope creep into regulator submission | Medium | High | Out of scope in PRD_v2; export is file-only; policy review at each milestone | Sponsor |

## 7. Open decisions

| Decision | Recommendation | Needed by |
| --- | --- | --- |
| Deployment platform (ADR-005) | Choose on the evaluation criteria in ADR-005 | Start of MVP-1 sprint 1 |
| Job queue (ADR-004) | Celery on Redis with the Postgres outbox | Start of MVP-0 sprint 1 |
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
