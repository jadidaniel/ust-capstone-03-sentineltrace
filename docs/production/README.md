# SentinelTrace production revamp: document set

Version 2.1 · 2026-12-18 · Status: draft for review.

Written for: the project team, compliance and security reviewers, and the sponsor.

This folder plans the move of the capstone prototype to a production application. The prototype itself stays in place and is the reference for behaviour.

## Reading order

| # | Document | What it answers |
| --- | --- | --- |
| 0 | [PRODUCT_PLAN.md](PRODUCT_PLAN.md) | Why it is a product: industry problems, positioning (overlay copilot), market (India first), packaging, pilot design, and the decisions of 2026-12-17 |
| 1 | [PRD_v2.md](PRD_v2.md) | What the product does: personas, MVPs, functional and non-functional requirements, guardrails, traceability to the capstone |
| 2 | [ARCHITECTURE.md](ARCHITECTURE.md) | How it is structured: containers, modules, data, sequences, security, platform-neutral service map |
| 3 | [TECH_SPEC.md](TECH_SPEC.md) | How it is built: stack, repository layout, API conventions, domain model, jobs, gateway contract, frontend, configuration |
| 4 | [TEST_STRATEGY.md](TEST_STRATEGY.md) | How it is proven: test levels, traceability, AI evaluation, non-functional and security tests, release gates |
| 5 | [DEPLOYMENT.md](DEPLOYMENT.md) | How it is released and run: environments, pipeline, migrations, canary, network controls, backup and DR, operations |
| 6 | [CI.md](CI.md) | Which CI job implements each release gate (G1, G2), with the tool and what fails the build; placeholders |
| 7 | [ROADMAP.md](ROADMAP.md) | When and who: sprints, milestones, team, dependencies, risks, open decisions |
| ADR | [adr/](adr/) | Decisions and their status |

## Decision status

| ADR | Decision | Status |
| --- | --- | --- |
| [001](adr/001-modular-monolith.md) | Modular monolith with enforced module boundaries | Accepted |
| [002](adr/002-react-spa-with-bff.md) | React + TypeScript SPA with the backend as BFF | Accepted |
| [003](adr/003-postgres-and-duckdb.md) | PostgreSQL as system of record; DuckDB for analytics | Accepted |
| [004](adr/004-job-queue.md) | Job queue: Celery on Redis with a Postgres outbox | Accepted (2026-12-18) |
| [005](adr/005-deployment-platform.md) | Deployment platform: portable package in the customer's environment; our own environment open | **Partly decided** |
| [006](adr/006-identity-document-attestation.md) | Identity documents verified by vendor attestation; no ID numbers stored | Accepted |
| [007](adr/007-guidance-retrieval.md) | Guidance retrieval (RAG): local open-source embeddings, pgvector, public corpus only | Proposed |
| [008](adr/008-model-hosting-per-customer.md) | Model hosting chosen per customer: Claude by default, self-hosted primary by install setting | Proposed |

## Relationship to the capstone

- `docs/PRD.md` (v1.1) is the capstone record and stays unchanged.
- `docs/PROGRESS.md` holds the prototype's status and the handoff for the capstone.
- The production documents reuse the prototype's requirement IDs (FR-01 to FR-14, P01 to P24) and show where each one lands (`PRD_v2.md` section 13).

## Open items that block the plan

The full list is in `PRD_v2.md` section 12 and `ROADMAP.md` section 5. The most important:
1. Our own demo, CI and internal-pilot environment (ADR-005; product packaging is decided).
2. Identity provider for non-production and production.
3. Licensed sanctions list provider and KYC document vendor.
4. Retention periods per jurisdiction.
5. Model provider data-retention terms and the ZDR header name.
