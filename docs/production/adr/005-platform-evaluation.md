# ADR-005 platform evaluation (input to ADR-005)

Status: working material for ADR-005. Product packaging was decided on 2026-12-18 (portable package); this evaluation now serves the still-open choice of our own demo, CI and internal-pilot environment, and the fit check for each customer install. Prepared 2026-12-16 from ADR-005, `ARCHITECTURE.md` section 8, `DEPLOYMENT.md` sections 1, 6, 7, 8, 11 and `ROADMAP.md` section 5. This is not a recommendation. Each cell says what the option must prove.

Owner: to be named by the sponsor

## Common baseline (same on all three options)
Kubernetes 1.30 or later with Pod Security "restricted"; PostgreSQL 16 or later with PITR and RLS; Redis 7 or later (or Valkey); S3-API object store with versioning and object lock; OIDC IdP with groups claim; mounted secrets; signed images; OTLP telemetry; egress proxy with allowlist; Helm chart with Argo CD. The option changes the service behind each interface, not the application.

## Comparison by criterion

| # | Criterion | Azure (AKS, Entra ID, Key Vault, Azure DB for PostgreSQL) | AWS (EKS, RDS, Secrets Manager, Bedrock if approved) | On-premises Kubernetes (OpenShift or kubeadm, CloudNativePG, Vault, MinIO) |
| --- | --- | --- | --- | --- |
| 1 | Data residency and approved regions (customer data, model traffic, backups, DR copy) | Every service that holds data, backups and the DR standby sit in approved regions. Object lock equivalent through Blob (native or S3 gateway): to verify. To confirm with client IT | Same test per region, including the DR region. Object Lock on S3: to verify. To confirm with client IT | Data centre location and the DR site meet the bank's rules. Customer data does not leave the site except to the model route. To confirm with client IT |
| 2 | Model provider route and retention (incl. ZDR header) | Direct API or Azure AI Foundry, per approval. Retention terms in writing. ZDR header name open. To confirm with procurement and legal | Direct API or Bedrock, per approval. Retention terms in writing. ZDR header name open. To confirm with procurement and legal | Direct API through the egress proxy only, host allowlisted. Retention terms in writing. To confirm with procurement and legal |
| 3 | Existing contracts and security certifications | Existing enterprise agreement covers the services needed. Certifications the bank requires are listed and checked. To confirm with procurement | Same test against existing AWS agreements. To confirm with procurement | Hardware, support and licence contracts for the platform, Vault and MinIO. Certifications for the software stack: to verify. To confirm with procurement |
| 4 | Operability: managed vs self-run, team skills | Mostly managed (database, cache, secrets). Team skills in AKS and Entra ID to be recorded. Must show the platform engineer plus team can run it | Mostly managed (database, cache, secrets). Team skills in EKS and IAM to be recorded. Must show the same | Mostly self-run (operators, Vault, MinIO, IdP). Heaviest on-call load (`DEPLOYMENT.md` section 9). Must show the team can run it, or the hiring or training cost |
| 5 | Cost at MVP-1 and MVP-3 sizing | Priced estimate for MVP-1 sizing (`DEPLOYMENT.md` section 11) and MVP-3 sizing, including standby, DR copy, GPU pool for fallback and egress proxy. To confirm with procurement; no prices assumed here | Same test. To confirm with procurement | Same test, including hardware and GPU nodes. To confirm with procurement |
| 6 | Exit path | Helm chart and images run unchanged elsewhere. Show what is provider-specific (database, secrets driver, object store, IdP) and how data moves out (PITR dump, object copy, audit export). Contract exit terms: to confirm with procurement | Same test | Same test. Moving to a cloud means the same data export. Contract exit terms: to confirm with procurement |

Each option must also show a second region (cloud) or second site (on-prem) that meets RPO 15 minutes and RTO 4 hours (`DEPLOYMENT.md` section 8). Under criterion 1.

## Weights (sponsor to set)

| Criterion | Weight (sponsor to set) |
| --- | --- |
| 1. Data residency and approved regions | |
| 2. Model provider route and retention (incl. ZDR header) | |
| 3. Existing contracts and security certifications | |
| 4. Operability and team skills | |
| 5. Cost at MVP-1 and MVP-3 sizing | |
| 6. Exit path | |

Owner: to be named by the sponsor

## Data the team needs to gather

| Item | Feeds criterion | Source | Status |
| --- | --- | --- | --- |
| Approved regions for customer data, backups, DR and model traffic | 1 | Client IT, DPO | Open |
| Existing cloud agreements, licences and required certifications | 3 | Procurement | Open |
| Model provider route (direct, Foundry or Bedrock), retention terms in writing, ZDR header name | 2 | Procurement and legal; model provider (`ROADMAP.md` sections 5 and 7) | Open |
| Team skills per platform, by person (Kubernetes, cloud managed services, operators, Vault, Entra ID or IdP) | 4 | Platform lead; names assigned by sponsor (`ROADMAP.md` section 3) | Open |
| MVP-3 sizing (only MVP-1 is in `DEPLOYMENT.md` section 11) | 5 | Platform lead | Open |
| Priced quotes for each option at both sizings | 5 | Procurement | Open |
| Status of the bank's IdP (Entra ID or other) and any existing on-prem identity service | 3, 4 | Client IT | Open |
| GPU availability for the in-cluster fallback model (cloud quota or on-prem node pool) | 4, 5 | Client IT | Open |

No real data is needed for this exercise. Use synthetic or masked data only.
