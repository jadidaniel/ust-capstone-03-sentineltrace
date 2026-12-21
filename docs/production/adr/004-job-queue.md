# ADR-004: Job queue: Celery on Redis with a Postgres outbox

Status: Accepted (Celery on Redis confirmed by the user, 2026-12-18; the [verify] items in the decision brief still need a short spike during implementation) · Date: 2026-12-16

## Context
SAR drafting takes 100 to 120 seconds on the fallback model and can take longer under load. Batch ingestion and detection run for minutes. These must not block requests, and a worker that dies mid-job must not lose the job. Events that change state must reach the queue exactly when the state changes.

## Decision
- Jobs run in a worker process from the same backend image, consuming a queue.
- **Broker and worker:** Celery with Redis as the broker, because the team knows it and Redis is already in the stack.
- **Job state** lives in PostgreSQL (`job` table: queued, running, succeeded, failed; attempts; lease expiry), not only in the broker.
- **Outbox:** a state change and its job or event row commit in one transaction. A relay process moves outbox rows to the broker in order per aggregate.
- **Reaper:** returns jobs whose lease expired to `queued`. Handlers are idempotent (key on job ID, batch ID or rule version, as in `TECH_SPEC.md` section 5).
- Per-provider concurrency limits live in Redis.

## Consequences
- No lost jobs on worker failure; no lost events on a broker outage.
- Two stores hold job state (PostgreSQL is authoritative; Redis holds the broker messages).
- Celery's default behaviour is wrapped so that job state is always written to PostgreSQL first.

## Alternatives considered
- **arq:** smaller and async-native, with a smaller community. A reasonable swap if the team prefers it; the outbox and job table are the same either way.
- **Kafka:** more than the scale needs and a heavier platform dependency. Revisit at MVP-3 scale if event volume grows.
- **Database-only queue (SKIP LOCKED):** simple, but it puts load on the primary database and gives no fan-out. Acceptable as a fallback if Redis is not approved.

## Decision brief (2026-12-16)

Purpose: give the sponsor enough to confirm or reject the default. This brief does not make the decision, and the Status line stays as it is until the sponsor confirms.

**Assumptions to confirm:** the team knows Celery (stated in the Decision section; not verified elsewhere in the repo). Redis 7 is already in the stack for cache, limits and the LLM breaker (TECH_SPEC section 1; ARCHITECTURE 6.3).

**Library claims:** items marked [verify] have not been checked against current Celery 5.x or arq documentation. They must be checked in a short spike before MVP-0 sprint 1.

| Criterion | A. Celery on Redis + Postgres outbox | B. arq + Postgres outbox | C. DB-only queue (SKIP LOCKED) |
| --- | --- | --- | --- |
| Fit with Redis in stack | Redis is already present, so no new service. It becomes a queueing dependency as well as cache and breaker | Same as A | No queueing dependency on Redis. Redis is still needed for per-provider limits and the breaker |
| Job state in PostgreSQL | Authoritative `job` row written in the same transaction as the state change. Redis holds messages only, so two stores must be reconciled | Same as A | One store. The job row is the queue, so there is nothing to reconcile |
| Lease and retry if a worker dies | Lease and reaper live in the `job` table (custom code). Celery's own redelivery on broker visibility timeout must be aligned with the lease [verify: `acks_late` and `visibility_timeout` behaviour on Redis] | Same reaper. arq retry and job timeout behaviour [verify] | `locked_until` column; claim with `FOR UPDATE SKIP LOCKED`; reaper is a periodic UPDATE. Simple, but polling load is on the primary database |
| Idempotent handlers | Not provided by any option. Keys from TECH_SPEC section 5 are required in all three | Same | Same |
| Testability with fakes | Eager mode and in-memory broker for unit tests [verify]. Lease and outbox behaviour needs a real Redis and Postgres in integration tests | Needs Redis or a fake; async test setup [verify] | Runs against real Postgres 16 (the test database). No broker fake to keep in step |
| Team familiarity | Assumed high (ADR wording). To confirm | Assumed low; smaller community | Assumed high for SQL; to confirm |
| Operational load | Worker, relay, Redis and Postgres to run and watch. Largest footprint | Same services as A, one fewer library to learn | Worker and relay on the existing Postgres. Load grows with job volume and poll rate |
| Exit path | Outbox and `job` table are portable. Task wrappers are coupled to the Celery API, so a switch rewrites them | Outbox and `job` table unchanged; swap the consumer | The table is the queue. Adding a broker later means adding the relay the outbox already describes |

**Recommendation:** keep A as the default if the sponsor confirms that the team knows Celery and that Redis is approved for production queueing. Run a short spike first to check the [verify] items. Option C is the simpler option on consistency and testability, and it is the right fallback if Redis is not approved or the team does not know Celery. Option B has no advantage stated in the ADR, so it is worth choosing only if the team prefers async-native code. Whichever option is chosen, the `job` table, reaper and idempotent handlers are required and carry most of the risk. Build them first.

**Questions the sponsor must answer to confirm:**

1. Does the team have hands-on Celery experience (or arq experience), so that the familiarity assumption holds?
2. Is Redis approved for production queueing, including managed Redis and data-residency terms, not only as a cache?
3. Is it acceptable that job state is held in two stores (PostgreSQL authoritative, Redis for messages)?
4. Will the team own the custom outbox relay and reaper code, and is that effort in the MVP-0 plan?
5. Are the lease length and retry limits from TECH_SPEC section 5 correct for SAR drafting (100 to 120 seconds on the fallback model, longer under load)?
6. Is a Postgres-based queue (option C) acceptable at expected volume if Redis is not approved?
7. Which role carries on-call for the worker and queue after go-live? (Role only; names are assigned by the sponsor.)
8. Is the spike (verifying the [verify] items) approved before MVP-0 sprint 1, and who runs it?
9. Once confirmed, should Status change to Accepted and ARCHITECTURE section 10 and ROADMAP section 7 be updated to match?
