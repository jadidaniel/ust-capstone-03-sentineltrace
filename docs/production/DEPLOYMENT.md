# SentinelTrace Production Deployment and Operations

Version 2.1 · 2026-12-18 (customer-installed product: release package, install modes, customer environments, support model) · Companion to `ARCHITECTURE.md`, `TECH_SPEC.md` and `TEST_STRATEGY.md`.

Written for: platform engineers, DevOps, release managers and on-call engineers.

**Status of the platform choice (ADR-005, partly decided 2026-12-18):** SentinelTrace is a product installed in the **customer's** environment (their cloud account or data centre). We build, test and publish one release package; the customer (or UST on their behalf) installs and runs it. Our own environment for demos, CI and the internal pilot is still open; parts that depend on it are marked "after ADR-005". The capstone's `docker-compose.prod.yml` is a reference for the controls only; it has not been run on a Docker host.

**Two kinds of environment in this document:**
- **Ours** (sections 1 to 3): where we build, test and demo. Synthetic data only.
- **The customer's** (sections 5 to 13): where the product runs on real data. "Production" below means a customer production install.

### Install modes

| Mode | For | Package | Model route (ADR-008) |
| --- | --- | --- | --- |
| Kubernetes | Banks and larger NBFCs | Helm chart, signed images | `claude` or `self_hosted` |
| Single-node Compose | Small NBFCs, pilots | Compose bundle from the same images | `claude` or `self_hosted` |
| Air-gapped | Customers with no outbound route | Either of the above plus an offline bundle (images, model weights, policy bundle, checksums) | `self_hosted` only |

## 1. Environments

| Environment | Owner | Purpose | Data | Access | Deploy trigger |
| --- | --- | --- | --- | --- | --- |
| `dev` | Us | Developer integration | Synthetic, small | Developers | Merge to main |
| `test` | Us | Automated, integration and install tests (Helm and Compose, both model modes) | Synthetic, fixed seed | CI and developers | Merge to main |
| `staging` | Us | Release candidates, E2E, performance, UAT | Synthetic, production-like size | Release team, Compliance (UAT) | Release candidate tag |
| `demo` and `pilot-internal` | Us | Sales demos; the internal pilot (weeks 15 to 18) | Synthetic only | UST analysts and guests | Published release |
| `customer-nonprod` | Customer | Customer UAT, mapping of their alert export, triage retraining | Masked or synthetic, per customer policy | Customer staff; UST support if granted | Customer change process |
| `customer-prod` | Customer | Live investigations | Real | Customer's named roles, break-glass logged | Customer change process, after G5 |

Rules:
- Only customer environments hold real data, and it never leaves them. Our environments hold synthetic data only. Each environment has its own database, buckets, keys, IdP application and model keys.
- Customer keys and secrets never exist in our environments.
- UST support access to a customer install is granted by the customer, time-bound, by role, and logged in the audit trail. Break-glass access needs two named people and raises an alert.

## 2. Artefacts

| Artefact | Built from | Contents | Signed |
| --- | --- | --- | --- |
| `sentineltrace-backend` image | `backend/` | Python 3.13 slim, app code, migrations, non-root user | Yes (cosign) |
| `sentineltrace-web` image | `frontend/` | Static build served by an unprivileged nginx, non-root | Yes (cosign) |
| `sentineltrace` Helm chart | `deploy/helm/` | Deployments, services, jobs, network policies, autoscalers, PDBs | Chart digest recorded |
| Policy bundle | `deploy/policies/` | Egress allowlist, rule packs, tool-description hashes, jurisdiction profiles | Digest recorded |
| Compose bundle | `deploy/compose/` | Single-node install of the same images | Digest recorded |
| Offline bundle | Release job | Images, chart, Compose bundle, policy bundle, approved self-hosted model weights, checksums and SBOMs | Bundle signed |
| Triage model artefact | Offline training job | Model file, feature list, validation report reference | Digest recorded; activation needs approval in the product |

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
  G4 -->|pass and approved| PUB[Publish signed release package and offline bundle]
  PUB --> CUS[Customer change record]
  CUS --> G5{G5 customer install gates}
  G5 -->|pass| PROD[(Customer production: canary on Kubernetes, blue-green on Compose)]
  G5 -->|fail| RB[Rollback to previous release]
```

Tooling:
- **CI:** GitHub Actions (the repository already uses it). Jobs are split by gate so a PR gate run stays under 15 minutes.
- **Delivery:** GitOps. The desired state for each environment lives in a deploy repository, and Argo CD syncs it. CI only updates image digests in that repository through a pull request.
- **Promotion** moves the same image digest from one environment to the next. Images are never rebuilt for a later environment.
- **Release channel:** customers pull signed releases from our registry, or receive the offline bundle. Each release has release notes, a migration note, an upgrade path from the previous two releases, and the test report (`TEST_STRATEGY.md` section 13).
- **Customer delivery:** where the customer runs GitOps, they point Argo CD (or their tool) at the chart version; otherwise they run the documented install or upgrade command.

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

These rules apply to customer installs. The customer owns the change window; UST supplies the plan.

- **Canary (Kubernetes installs):** 5% of traffic to the new version for 30 minutes, then 50%, then 100%. The canary is promoted only when the SLO checks pass (error rate, drafting p95, failover rate, audit write failures).
- **Rollback:** automatic when a canary check fails. Manual rollback is a single action that moves traffic back to the previous digest. Database changes follow the expand and contract rules, so the previous code still runs after the rollback.
- **Feature flags** control new features per tenant and role (FR-ADM-05). A flag is turned on after the release, not during it.
- **Compose installs:** blue-green on the same host (start the new stack, run smoke tests, switch the proxy, keep the old stack for rollback), or a short maintenance window agreed with the customer.
- **Maintenance windows** are not needed for normal Kubernetes releases. Migrations that need one are scheduled with the customer's business owner.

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
| Self-hosted model server | Deployment with GPU | 1 as fallback (2 for MVP-3); sized to the drafting load in `self_hosted` mode (at least 2) | Queue depth | GPU node pool; required in `self_hosted` and air-gapped installs |
| Triage scoring | Part of `worker` | n/a | Queue depth | CPU only |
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
- **Egress:** in `claude` mode the proxy allows the approved model provider host (and no other), the IdP host, and the vendor webhook source range inbound only. In `self_hosted` mode no model host is allowed; in air-gapped mode there is no outbound route at all. Everything else is refused and logged (P17).
- **Alert intake:** the customer's monitoring tool reaches the ingestion route through the ingress (REST, mutual TLS or a client credential) or drops files in the object store; no inbound path from outside the customer's network.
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
- **Support model:** the customer's operations team runs the install (first line). UST provides second-line product support under the support agreement, with time-bound access the customer grants. Compliance (the customer's) is the escalation path for any data or approval issue.
- **Telemetry stays with the customer:** OTLP goes to the customer's collector. Nothing is sent to UST by default; a support bundle (logs within the field allowlist, metrics, version, guardrail status; no prompt, narrative or customer data) is exported by the customer when needed.
- **Incident handling:** severity levels match `TEST_STRATEGY.md` section 12. A data-exposure incident follows the bank's breach process; the security owner notifies the DPO within the required window.

## 10. Change management

- Production changes need a change record (what, why, risk, rollback, approver). Standard changes (routine image updates through the pipeline) are pre-approved by category.
- Changes to prompts, rules, thresholds, list sources, jurisdiction profiles, the model mode and triage model versions need approval in the application (four-eyes; Model Risk for triage models), in addition to the customer's change record. Their effective date and version are shown on the audit trail.
- Emergency changes need the on-call lead and a Compliance officer. They are reviewed within two business days.

## 11. Capacity and cost

- Budget: token budgets per tenant and per user (FR-AI-04) bound model spend. The cost dashboard reports spend by provider, purpose and tenant.
- Sizing starting point for MVP-1 (50 investigators): 3 API pods and 2 worker pods at 1 vCPU and 2 GiB each; PostgreSQL with 4 vCPU and 16 GiB; Redis 1 GiB. Re-measure in the performance run before MVP-1 exit.
- Single-node Compose starting point (small NBFC, up to about 10 investigators): one host with 8 vCPU and 32 GiB, plus a GPU if `self_hosted`. To be measured during the internal pilot.
- `self_hosted` installs: GPU sizing for the drafting load is open (ADR-008); the prototype's CPU model (about 100 to 120 s per SAR) is too slow to be primary.

## 12. Deployment checklist (per production release)

- [ ] G1 to G4 passed with the report attached.
- [ ] Images signed and SBOMs attached; admission policy verified.
- [ ] Migration reviewed; expand step only, or contract step with approval.
- [ ] Feature flags set to off for new features.
- [ ] Canary plan and SLO checks configured.
- [ ] Rollback steps rehearsed on staging for this release.
- [ ] Change record approved; Compliance approval for prompt, rule and threshold changes.
- [ ] On-call and the escalation path confirmed for the release window.
- [ ] Model mode confirmed; for `self_hosted`, the golden-set evaluation on that model attached.
- [ ] Active jurisdiction profile and triage model version are approved versions.
- [ ] Post-release check: the chain verifier passes; the guardrail status endpoint shows 24 controls active; a synthetic smoke case runs end to end (alert to score to closure note).

## 13. Pre-production readiness (before the first real-data go-live at each customer)

- Penetration test closed or accepted in writing.
- Threat model signed.
- DR drill passed within the last quarter.
- Runbooks reviewed by on-call.
- Retention periods confirmed by Compliance (PRD_v2 section 12).
- Identity provider, vendor attestation provider and sanctions list provider contracts in place.
- Data protection impact assessment (DPIA) completed and approved by the DPO.
- Model provider data-retention terms confirmed in writing; ZDR header name confirmed (see `TECH_SPEC.md` section 9). Not needed for `self_hosted` installs.
- Platform fit check passed (ADR-005): Kubernetes version or Compose host, PostgreSQL with `pgvector`, object lock, IdP, GPU where needed.
- Alert source mapping for the customer's monitoring tool tested in `customer-nonprod`.
- Triage model validation pack on the customer's own masked data signed by their Model Risk owner (until then, the queue may show the score only as advisory, labelled as trained on synthetic data, or hide it).
- Jurisdiction profile values confirmed by the customer's Compliance team.
- Support agreement and support-access procedure in place.
