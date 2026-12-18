# ADR-004: Job queue: Celery on Redis with a Postgres outbox

Status: Accepted (sponsor confirmed Celery on Redis with a Postgres outbox, 2026-12-18) · Date: 2026-12-16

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


## Implementation and spike (2026-12-18)

**What was built** (`backend/`): `app/core/celery_app.py` (Celery factory), `app/core/outbox.py` (outbox table model, `add_outbox`, `OutboxRelay`), `app/sar_celery.py` (`CeleryDraftQueue` behind the existing `DraftQueue` port, three tasks, beat schedule), `app/queue_wiring.py`, `app/worker.py` (entrypoint), migration `queue_0004`. `InProcessQueue` and `FakeQueue` stay. `QUEUE_BACKEND=inprocess` is the default; `celery` needs `REDIS_URL` or `REDIS_URL_FILE`.

**Choices:**
- **Job state:** the existing `sar_job` table is the `job` table (status queued, running, succeeded, failed; attempts; `lease_expires_at`; progress; failure code). It already had what this ADR asks for, so no second table. A later job type (ingestion, detection) needs its own job table or a generalisation; that is open.
- **Outbox:** new table `queue_outbox` (`seq` orders rows; `dedupe_key` is unique; payload is IDs only; `last_error` is an exception class name). `SarService.start_drafting` accepts an `on_job_created` hook so the outbox row commits in the transaction that creates the job. `enqueue` after the commit is then a no-op that makes one best-effort relay round. If the hook is not wired, `enqueue` writes the row itself and a crash between the two is repaired by the reaper.
- **Relay:** only the oldest unpublished row per aggregate is eligible in a round, so a later row cannot overtake an earlier one even with two relays running (`FOR UPDATE SKIP LOCKED` on PostgreSQL). A broker error blocks that aggregate only. Delivery is at least once. Runs after each enqueue and as a beat task every 5 s.
- **Reaper:** beat task every 60 s calling the existing `requeue_stale_jobs`, then `redeliver` for each returned job. The dedupe key is job ID plus attempt number, so a second attempt is a new message and a lost message for the same attempt is redelivered by resetting its row.
- **Idempotency:** `DraftingWorker.run` claims a job only while it is `queued`, so a duplicate delivery returns without a model call (tested: three deliveries, one model call).
- **Celery settings:** `task_acks_late`, `task_reject_on_worker_lost`, `worker_prefetch_multiplier=1`, `task_time_limit` equal to the lease (10 min), `visibility_timeout` 3600 s (setting `CELERY_VISIBILITY_TIMEOUT_S`; the factory refuses a value not longer than the lease), JSON only, `shared=False` on the tasks.

**Spike on the [verify] items** (Celery 5.7.0, kombu 5.7.0, redis-py 8.2.1 as pinned, Python 3.13, Windows, no Docker, no Redis):

| Item | Checked | Result |
| --- | --- | --- |
| Eager mode for unit tests | Ran a task with `task_always_eager` and `apply_async` | Works (result returned in process). `send_task` ignores eager mode (Celery warns `AlwaysEagerIgnored`), and the relay uses `send_task`, so tests use a fake publisher and `Task.apply`, not eager `send_task`. |
| In-memory broker | `memory://` with `send_task`, then read from the queue | Works: the message arrives with the task name in its headers and the kwargs in the body. Used for the Celery app in tests; no worker process was started. |
| `visibility_timeout` option | Read kombu's Redis transport source; set `broker_transport_options` and read it back from a connection | The option exists, default 3600 s, and is applied per channel. Redis redelivers an unacknowledged message once it is older than this, checked by a periodic sweep (`restore_visible`, every `unacked_restore_interval` x `unacked_restore_throttle` = about 100 s by default). So redelivery can be later than the timeout by up to that sweep period. |
| `acks_late` and `reject_on_worker_lost` | Confirmed the config keys exist and take effect on the task objects; read `celery/worker/request.py` | Config is accepted. The actual redelivery after a killed worker was NOT observed. |
| Lease versus redelivery | Reasoned from the above | Visibility timeout must exceed the lease and the task time limit, or Redis delivers a message a second time while the first run is alive. Handled by the factory check and by job-ID idempotency; the second delivery would be a no-op. |
| Per-provider concurrency limits in Redis | Not checked | Not built. |
| arq | Not checked (not chosen) | n/a |

**Could not check (no Docker, no Redis, no PostgreSQL here):** a real Redis round trip; a real worker killed mid-task and the message coming back; the `SKIP LOCKED` relay under two concurrent relays on PostgreSQL; the partial index and `queue_0004` on PostgreSQL; beat running two schedules. Marked tests exist and are skipped without `TEST_REDIS_URL` or `TEST_DATABASE_URL` (`backend/tests/queue/test_queue_integration.py`). Redelivery timing under a real kill, and the sweep period, should be measured in the performance run.
