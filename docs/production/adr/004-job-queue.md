# ADR-004: Job queue: Celery on Redis with a Postgres outbox

Status: Proposed (default; confirm at the start of MVP-0 sprint 1) · Date: 2026-12-16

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
