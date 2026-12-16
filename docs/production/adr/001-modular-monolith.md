# ADR-001: Modular monolith with enforced module boundaries

Status: Accepted · Date: 2026-12-16

## Context
The prototype is one Python service with about 8,000 lines across engine, guardrails, API and UI. The team is about seven people. Microservices would add network hops, distributed transactions and operational load before the domain boundaries are proven. The team still needs clear ownership and the option to split later.

## Decision
Build one backend deployable with modules `identity`, `ingestion`, `detection`, `screening`, `cases`, `sar`, `kyc`, `ai_gateway`, `audit`, `admin` and `reporting`. Each module has `api/`, `service/`, `repository/`, `models/` and `schemas/` layers. Modules talk only through service interfaces or domain events. An import-linter contract enforces this in CI.

## Consequences
- One image, one migration history, one release train for the backend.
- Module boundaries are checked by tooling, so a later split to services has a clear cut line.
- Workers run from the same image as a separate process type, so there is one codebase for jobs and requests.
- Scaling is by process type and by replica, not by module.

## Alternatives considered
- **Microservices now:** rejected for team size and the cost of distributed consistency for the audit chain.
- **Keep the prototype layout:** rejected; it has no persistence layer, and the API file is too large to own.
