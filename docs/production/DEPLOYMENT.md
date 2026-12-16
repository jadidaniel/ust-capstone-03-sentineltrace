# SentinelTrace Production Deployment and Operations

Version 2.0 · 2026-12-16 · Companion to `ARCHITECTURE.md`, `TECH_SPEC.md` and `TEST_STRATEGY.md`.

Written for: platform engineers, DevOps, release managers and on-call engineers.

**Status of the platform choice:** open (ADR-005). This document describes what every platform must provide. The platform-specific parts are marked "after ADR-005". The capstone's `docker-compose.prod.yml` is a reference for the controls only; it has not been run on a Docker host and is not a deployment target.

## 1. Environments

| Environment | Purpose | Data | Access | Deploy trigger |
| --- | --- | --- | --- | --- |
| `dev` | Developer integration | Synthetic, small | Developers | Merge to main |
| `test` | Automated and integration tests with real services | Synthetic, fixed seed | CI and developers | Merge to main |
| `staging` | Release candidates, E2E, performance, UAT | Synthetic, production-like size | Release team, Compliance (UAT) | Release candidate tag |
| `prod` | Live investigations | Real (in production only) | Named roles, break-glass logged | Approved release, after G5 |

Rules:
- Only `prod` holds real data. Each environment has its own database, buckets, keys, IdP application and model keys.
- Production keys and secrets never exist in a lower environment.
- Production access is by role, time-bound, and logged in the audit trail. Break-glass access needs two named people and raises an alert.

## 2. Artefacts

| Artefact | Built from | Contents | Signed |
| --- | --- | --- | --- |
| `sentineltrace-backend` image | `backend/` | Python 3.13 slim, app code, migrations, non-root user | Yes (cosign) |
| `sentineltrace-web` image | `frontend/` | Static build served by an unprivileged nginx, non-root | Yes (cosign) |
| `sentineltrace` Helm chart | `deploy/helm/` | Deployments, services, jobs, network policies, autoscalers, PDBs | Chart digest recorded |
| Policy bundle | `deploy/policies/` | Egress allowlist, rule packs, tool-description hashes | Digest recorded |

Each build produces an SBOM (Syft, SPDX format) attached to the image.

## 3. Pipeline

```mermaid
flowchart LR
  PR[Pull request] --> G1{G1 PR gates}
  G1 -->|pass| M[Merge to main]
  M --> G2{G2 main gates}
  G2 -->|pass| IMG[Build, scan, SBOM, sign images]
  IMG --> REG[(Signed registry)]
  REG --> DEV[Deploy to dev]
  DEV --> TEST[Deploy to test, integration suite]
  TEST --> RC[Release candidate tag]
  RC --> G3{G3 staging gates}
  G3 -->|pass| STG[(Staging)]
  STG --> G4{G4 pre-release}
  G4 -->|pass and approved| PRD[Production change record]
  PRD --> G5{G5 production gates}
  G5 -->|pass| PROD[(Production canary then full)]
  G5 -->|fail| RB[Automatic rollback]
```

Tooling:
- **CI:** GitHub Actions (the repository already uses it). Jobs are split by gate so a PR gate run stays under 15 minutes.
- **Delivery:** GitOps. The desired state for each environment lives in a deploy repository, and Argo CD syncs it. CI only updates image digests in that repository through a pull request.
- **Promotion** moves the same image digest from one environment to the next. Images are never rebuilt for a later environment.

## 4. Database migrations

- Alembic runs as a Kubernetes Job (or the platform's equivalent) before the new API pods start.
- Each migration follows the **expand and contract** pattern:
  1. Expand: add new columns or tables that the old and new code can both use.
  2. Deploy the new code, which writes both forms if needed.
  3. Backfill in batches, with progress recorded.
  4. Contract: remove the old columns in a later release, after the old code is gone.
- No migration takes an exclusive lock on a large table during business hours. Index creation uses the concurrent form.
- Every migration has a tested down path, or is marked irreversible in its header and needs a written approval.
- Audit table migrations need Compliance approval because the chain depends on them.

## 5. Release strategy

- **Canary:** 5% of traffic to the new version for 30 minutes, then 50%, then 100%. The canary is promoted only when the SLO checks pass (error rate, drafting p95, failover rate, audit write failures).
- **Rollback:** automatic when a canary check fails. Manual rollback is a single action that moves traffic back to the previous digest. Database changes follow the expand and contract rules, so the previous code still runs after the rollback.
- **Feature flags** control new features per tenant and role (FR-ADM-05). A flag is turned on after the release, not during it.
- **Maintenance windows** are not needed for normal releases. Migrations that need one are scheduled with the business owner.

## 6. Runtime topology (platform-neutral)

| Workload | Kind | Replicas (MVP-1 starting point) | Scaling signal | Notes |
| --- | --- | --- | --- | --- |
| `api` (backend, API process) | Deployment | 3 | CPU and request rate | Stateless; PodDisruptionBudget min 2 |
| `worker` (backend, worker process) | Deployment | 2 | Queue depth per queue | Scale to zero is not used for drafting |
| `web` (React static) | Deployment | 2 | CPU | Served behind the ingress |
| `migrate` | Job | per release | n/a | Pre-deploy hook |
| `retention` and `chain-verify` | CronJob | daily | n/a | Retention and audit chain checks |
| `reaper` | Deployment (in worker) | 1 | n/a | Returns expired job leases to the queue |
| PostgreSQL | Managed service or operator | primary plus one synchronous standby | n/a | PITR enabled |
| Redis | Managed service or operator | primary plus replica | n/a | Limits and breaker state |
| Fallback model server | Deployment with GPU | 1 (2 for MVP-3) | Queue depth | Optional node pool with GPU |
| OTel collector | Deployment (DaemonSet optional) | 2 | n/a | No public port |

Node pools: one general pool for API, worker and web; one GPU pool for the fallback model, if used, tainted so that only the model pods run there.

## 7. Network and security controls

- **Ingress:** the only public entry point, with TLS and a WAF. Routes `/` to the web app and `/api` to the API.
- **NetworkPolicies:** default deny in each namespace. Allowed flows:
  - ingress to `web` and `api`
  - `api` and `worker` to PostgreSQL, Redis and the object store
  - `api` and `worker` to the OTel collector
  - `worker` and `api` to the AI gateway's egress proxy only
  - `api` to the IdP's discovery and token endpoints
  - the fallback model server reachable only from the gateway
- **Egress:** the proxy allows the model provider host (and no other), the IdP host, and the vendor webhook source range inbound only. Everything else is refused and logged (P17).
- **Pod security:** Pod Security "restricted" profile; non-root user; read-only root filesystem with tmpfs for `/tmp`; all Linux capabilities dropped; `allowPrivilegeEscalation: false`; seccomp `RuntimeDefault`.
- **Images:** pulled only from the signed registry; the admission controller verifies signatures and rejects images with critical vulnerabilities.
- **Secrets:** mounted through the platform's secret store driver (after ADR-005). Rotation: database credentials every 90 days (dynamic credentials preferred); model and session keys every 180 days with dual-key overlap.
- **Service identity:** workload identity per service account; no long-lived cloud keys in pods.
- **mTLS** between services where the mesh or platform supports it. Otherwise TLS with certificate rotation.

## 8. Backup, recovery and DR

| Data | Method | Frequency | Retention |
| --- | --- | --- | --- |
| PostgreSQL | Continuous WAL archive plus daily full backup | Continuous, daily full | 35 days PITR; monthly copies for 1 year |
| Object store | Versioning and object lock on the buckets | Continuous | As per retention policy |
| Audit export | Write-once copy of each chain head daily | Daily | As per retention policy (5 years default) |
| Configuration and rules | Git | Every change | Indefinite |
| Redis | No backup (rebuildable state) | n/a | n/a |

- **RPO 15 minutes** is met by WAL archiving with a 5-minute archive interval. **RTO 4 hours** is met by a documented restore runbook, rehearsed each quarter.
- **DR strategy:** active-passive. A second region (or second site on-premises) holds a standby database replica and a copy of the object store. Promotion is a runbook with two approvals. Active-active is out of scope for MVP-3.
- **Restore drill:** each quarter, restore to a clean environment, run the smoke suite and the chain verifier, and record the time taken. Results go to the release record.

## 9. Observability and operations

- **Dashboards:** API health (latency, errors), drafting (duration, fallback rate, failures), queues (depth, age, failures), guardrails (blocks by control), audit (write failures, chain status), infrastructure (CPU, memory, database, Redis).
- **SLOs:**

| SLO | Target | Window |
| --- | --- | --- |
| Investigation API availability | 99.5% (MVP-1), 99.9% (MVP-3) | 30 days |
| Drafting success within 3 min | 95% | 30 days |
| Audit write success | 99.99% (fail-closed) | 30 days |
| Failover answer available | 99% of forced-failure drills | Each drill |

- **Alerts** (paging for critical): audit write failure; chain verification break; API availability below SLO burn rate; drafting p95 above 3 minutes for 15 minutes; breaker open for more than 5 minutes; queue age above 30 minutes; certificate or secret expiry within 14 days.
- **Runbooks** (written before MVP-1 go-live): model provider outage; breaker stuck open; drafting queue backlog; audit chain break; database failover; secret rotation; restore from backup; tenant data erasure; rollback; sign-in failures from the IdP.
- **On-call:** a primary and secondary rota for the platform, with Compliance as the escalation path for any data or approval issue.
- **Incident handling:** severity levels match `TEST_STRATEGY.md` section 12. A data-exposure incident follows the bank's breach process; the security owner notifies the DPO within the required window.

## 10. Change management

- Production changes need a change record (what, why, risk, rollback, approver). Standard changes (routine image updates through the pipeline) are pre-approved by category.
- Changes to prompts, rules, thresholds and list sources need Compliance approval in the application (four-eyes), in addition to the change record. Their effective date and version are shown on the audit trail.
- Emergency changes need the on-call lead and a Compliance officer. They are reviewed within two business days.

## 11. Capacity and cost

- Budget: token budgets per tenant and per user (FR-AI-04) bound model spend. The cost dashboard reports spend by provider, purpose and tenant.
- Sizing starting point for MVP-1 (50 investigators): 3 API pods and 2 worker pods at 1 vCPU and 2 GiB each; PostgreSQL with 4 vCPU and 16 GiB; Redis 1 GiB. Re-measure in the performance run before MVP-1 exit.

## 12. Deployment checklist (per production release)

- [ ] G1 to G4 passed with the report attached.
- [ ] Images signed and SBOMs attached; admission policy verified.
- [ ] Migration reviewed; expand step only, or contract step with approval.
- [ ] Feature flags set to off for new features.
- [ ] Canary plan and SLO checks configured.
- [ ] Rollback steps rehearsed on staging for this release.
- [ ] Change record approved; Compliance approval for prompt, rule and threshold changes.
- [ ] On-call and the escalation path confirmed for the release window.
- [ ] Post-release check: the chain verifier passes; the guardrail status endpoint shows 24 controls active; a synthetic smoke case runs end to end.

## 13. Pre-production readiness (before the first real-data go-live)

- Penetration test closed or accepted in writing.
- Threat model signed.
- DR drill passed within the last quarter.
- Runbooks reviewed by on-call.
- Retention periods confirmed by Compliance (PRD_v2 section 12).
- Identity provider, vendor attestation provider and sanctions list provider contracts in place.
- Data protection impact assessment (DPIA) completed and approved by the DPO.
- Model provider data-retention terms confirmed in writing; ZDR header name confirmed (see `TECH_SPEC.md` section 9).
