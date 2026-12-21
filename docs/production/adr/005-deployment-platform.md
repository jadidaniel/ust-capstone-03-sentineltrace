# ADR-005: Deployment platform (partly decided)

Status: **Partly decided** 2026-12-18. Product packaging is decided (below). Our own demo, CI and internal-pilot environment is still **open**; decide in S0.5 · Date opened: 2026-12-16

## Context
The sponsor has not chosen a platform. The choice depends on data-residency rules, the bank's existing cloud agreements and contracts, the model provider route, and the team's skills. The prototype's Docker Compose file is a reference for controls and has never run on a Docker host, so it does not decide this.

## Decision 2026-12-18: the product ships as a portable package
From the product decisions in `PRODUCT_PLAN.md` (decision 5: customer VPC or on-premises by default):
- SentinelTrace is installed **in the customer's environment** (their cloud account or data centre), not hosted by us, for regulated banks and NBFCs.
- The release artefact is one package: signed images, the Helm chart, and a Docker Compose variant for small single-node installs (NFR-15).
- The package must run on each of the three options below without code change. Provider-specific pieces (database operator, secrets driver, object store, IdP) sit behind configuration.
- An **air-gapped mode** is supported: no outbound route, self-hosted model only (ADR-008).
- Managed single-tenant SaaS is a later option for fintechs and does not change the package.

What stays open: where **we** run demos, CI install tests and the internal pilot. Use the evaluation below for that choice, with lighter weight on residency (synthetic data only).

## What is already fixed (independent of the platform)
- Kubernetes-compatible workloads, with Pod Security "restricted".
- Managed or operator-run PostgreSQL 16 or later with PITR, Redis 7 or later, and an S3-API object store with object lock.
- OIDC identity provider, secrets from a mounted secret store, signed images, OTLP telemetry.
- An egress proxy with an allowlist for model traffic.
- Helm chart as the deployment artefact; GitOps through Argo CD.

The platform-neutral mapping is in `ARCHITECTURE.md` section 8.

## Options under consideration
| Option | Typical fit |
| --- | --- |
| Azure (AKS, Entra ID, Key Vault, Azure Database for PostgreSQL) | Microsoft 365 estate, Entra ID already in use |
| AWS (EKS, RDS, Secrets Manager, Bedrock if approved) | Existing AWS agreements, Bedrock route for the model |
| On-premises Kubernetes (OpenShift or kubeadm, CloudNativePG, Vault, MinIO) | Data must stay in the bank's data centre |

## Evaluation criteria (weights to be set by the sponsor)
1. Data residency and approved regions for customer data and model traffic.
2. Model provider route and its data-retention terms, including the ZDR header.
3. Existing contracts and security certifications.
4. Operability: managed services versus self-run, and the team's skills.
5. Cost at the MVP-1 and MVP-3 sizing in `DEPLOYMENT.md` section 11.
6. Exit path: how easily the workload moves to another option.

## Decision process
1. Sponsor names the owner and sets the weights (week 0 of MVP-1).
2. Platform lead prepares a one-page comparison on the criteria above with the client IT and security teams.
3. Decision recorded in this file with the date and the chosen option.
4. Terraform modules (or the chosen equivalent) are written after the decision; Helm stays the same.

Evaluation material for step 2: [005-platform-evaluation.md](005-platform-evaluation.md).

## Consequences
- CI installs the package on a local Kubernetes cluster and on Compose for every release candidate, so portability is tested continuously.
- Each customer install needs a short platform fit check (Kubernetes version, PostgreSQL with `pgvector`, object lock, IdP, GPU if self-hosted primary).
- The team builds and tests on a local Kubernetes cluster and on Compose for development only, until our own environment is chosen.
- No real data goes to any environment until the decision and the pre-production readiness list (`DEPLOYMENT.md` section 13) are complete.
