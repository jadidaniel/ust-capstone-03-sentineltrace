# SentinelTrace backend (S0.1 skeleton)

Production backend skeleton: app factory, settings, problem details, security headers, and the module layout from `docs/production/ARCHITECTURE.md` section 4. It has no business routes yet. The only routes are the public probes `GET /healthz` and `GET /readyz`.

Python 3.13 is required.

## Setup

From this folder (`backend/`):

```
python -m pip install -e ".[dev]"
```

## Run

```
uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000
```

`/docs` and `/redoc` are disabled because the strict Content-Security-Policy would block their scripts. The OpenAPI document is served at `/api/v1/openapi.json`.

## Test, lint and import check

Run each command from `backend/`:

```
python -m pytest                 # unit tests, including the import-contract tests
python -m ruff check .           # lint (rules in pyproject.toml)
python -m ruff format --check .  # formatting
lint-imports                     # import-linter contracts (ARCHITECTURE 4.1)
```

`pytest` runs without network access and without any secret. The import-contract tests copy the package to a temporary folder to check that a bad import is caught; the committed tree is never changed.

## Environment variables

Settings are read by `app/core/settings.py`. A secret is never a plain variable. Its value is read from the file named by the `*_FILE` variable.

| Variable | Secret | Purpose |
| --- | --- | --- |
| `ENVIRONMENT` | no | `dev` (default), `test`, `staging` or `prod`. Any other value stops startup. |
| `DATABASE_URL` | no | PostgreSQL URL without a password. Required in `prod`. A URL with an embedded password is rejected. |
| `DATABASE_PASSWORD_FILE` | yes | Path to a file holding the database password. Required in `prod`. |
| `SESSION_KEY_FILE` | yes | Path to the session signing key. Required in `prod`. |
| `OIDC_ISSUER`, `OIDC_CLIENT_ID` | no | Identity provider settings (used from S0.1 OIDC work). |
| `OIDC_CLIENT_SECRET_FILE` | yes | Path to the BFF client secret. Required in `prod`. |
| `AUDIT_HASH_KEY_FILE` | yes | Optional path to the HMAC key for the audit chain. |

Rules:

- A `.env` file in this folder is read only when `ENVIRONMENT` is `dev` (or unset). In every other environment, only real environment variables are read.
- In `prod`, startup stops with a message that names the missing variable. It never prints a value.
- Error messages name a variable and a rule. They never include a configured value or the contents of a secret file.

## Database

Schema v1 (identity, cases, sar, audit) lives in `app/modules/*/models/`. Alembic revision `0001` in `migrations/versions/` creates it. Repositories are in each module's `repository/` package. Nothing creates tables with `create_all`.

Run from `backend/`. The URL comes from `DATABASE_URL`; when `DATABASE_PASSWORD_FILE` is set, the password is read from that file:

```
ENVIRONMENT=dev DATABASE_URL=sqlite:///./local.db python -m alembic upgrade head
python -m alembic downgrade base
python -m alembic -x app_role=sentinel_app upgrade head   # PostgreSQL: also revokes UPDATE, DELETE, TRUNCATE on audit_event
```

Tests:

- `tests/persistence/` runs on in-memory SQLite, built by the real migration. It covers the constraints SQLite can express (HITL flag, four-eyes, state values, sequence uniqueness, hash chain, tamper detection, append-only triggers).
- The `postgres` marker covers append-only behaviour on PostgreSQL. Set `TEST_DATABASE_URL` to an empty, disposable database (for example `postgresql+psycopg://user@localhost:5432/sentinel_test`). The tests run the migration there. Without the variable they are skipped.

Verified only on PostgreSQL, not on SQLite: the `audit_event` and `sar_version` triggers (`RAISE EXCEPTION`, `TRUNCATE` trigger), the optional `app_role` revoke, and the PostgreSQL column types.

## Layout

```
app/
  main.py              app factory and probes
  core/settings.py     settings and secret resolution
  core/errors.py       RFC 7807 problem details (names field and rule, no values)
  core/security_headers.py  TECH_SPEC section 3 headers on every response
  modules/<name>/      api/ service/ repository/ models/ schemas/ per module
tests/                 pytest suite
pyproject.toml         project, ruff, pytest and import-linter configuration
```

The module packages hold the schema v1 models and repositories (see Database); the other modules are still empty. A module's `repository/` and `models/` packages must not be imported by another module, and inside a module `api/` must not import `repository/` or `models/`, and `service/` must not import `api/`.

## Rate limits and breaker

Both use Redis (`REDIS_URL`, or `REDIS_URL_FILE` when the URL carries a password). Settings and defaults
come from TECH_SPEC section 9.

**Per-user rate limit** (`app/core/ratelimit.py`, PRD NFR-05). Fixed window per key
`rl:v1:<route>:<user_id>`; the key never includes the request body. Default
`RATE_LIMIT_PER_USER_MIN=10` per minute on drafting and onboarding routes. A route opts in with
`Depends(rate_limit(route_name, limit))`. Over the limit the response is 429 with `Retry-After`
(seconds left in the window) and an RFC 7807 body that carries no request values. The factory
is not registered on any route yet, because this branch has no drafting or onboarding routes.

**Fail closed.** If Redis cannot be reached, the limiter refuses: 503 with a problem body. A missing
user ID gets 401. Nothing is admitted because a counter could not be read.

**Circuit breaker** (`app/modules/ai_gateway/breaker.py`, ARCHITECTURE 6.3, FR-AI-08). The state is
in Redis, so every replica sees the same breaker. Settings: `BREAKER_FAILURE_THRESHOLD` (default 3)
and `BREAKER_COOLDOWN_S` (default 30).

| State | Behaviour |
| --- | --- |
| `closed` | Calls go to Claude. Failures count in a window; `BREAKER_FAILURE_THRESHOLD` failures open it. A success clears the count. |
| `open` | Calls skip Claude and go to the fallback until `BREAKER_COOLDOWN_S` has passed. |
| `half_open` (derived) | After the cool-down, one probe wins a Redis `SET NX` lock and calls Claude. Other callers get the fallback. A successful probe closes the breaker. A failed probe reopens it with a new cool-down. The probe lock expires after 120 s, so a probe that never reports cannot hold the breaker half-open. |

If Redis is unreachable, the breaker answers "not allowed" and the call goes to the fallback. The breaker
is connected to `LLMRouter` through its existing `breaker=` argument. The default is still the in-process
breaker, so nothing reads `REDIS_URL` for the breaker yet.

**Not verified.** The tests run on fakeredis only, not a real Redis. The fixed-window behaviour at a
window boundary, the Lua-free MULTI transactions, Redis Cluster and failover, and clock skew between
hosts (the breaker uses wall-clock `time.time`) are untested.
