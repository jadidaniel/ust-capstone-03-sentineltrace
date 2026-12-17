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

## Audit

Audit events (FR-AUD-01, FR-AUD-02, FR-AUD-04) live in `app/modules/audit/`.

- **Event types** are a closed list, `AuditEventType` in `app/modules/audit/schemas/`: `sar.draft_created`, `sar.version_created`, `sar.approved`, `sar.rejected`, `sar.filed`, `case.created`, `case.transitioned`, `case.erased`, `access.denied`, `sign_in`, `admin.changed`. The writer refuses any other value, and the refusal does not echo it.
- **Payload refs** carry IDs only, as `<kind>:<uuid>` (for example `sar_version:<uuid>`). Free text, card-shaped values and identifiers such as `txn:TXN-0001` are refused. Schema v1 stores one ref per event, so more than one is refused.
- **Writing** goes through `AuditWriter(session).record(...)`. The row is written in the caller's transaction and the hash links to the previous event of the same tenant. The SAR and case services receive an `AuditRecorder` as a required argument; they import only `app/modules/audit/schemas/`, never the audit service or repository.
- **Fail closed:** if the audit write raises, the exception propagates and the caller must not commit. The SAR or case change then rolls back with it.
- **Verification:** `AuditWriter(session).verify_chain(tenant_id)` returns `ok`, or the first broken `sequence_no` and the rule it broke.

Verified on SQLite in `tests/audit/`: the event types and actors, the one-event-per-action wiring, the rollback on a failed write, the refusals, and the chain check after a row is altered (with the trigger dropped, as a database user would have to).

Verified only on PostgreSQL: that the `audit_event` append-only triggers refuse `UPDATE`, `DELETE` and `TRUNCATE` (`tests/persistence/test_postgres_append_only.py`, marker `postgres`).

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

The module packages hold the schema v1 models and repositories (see Database), and the audit, sar and cases services (see Audit); the other modules are still empty. A module's `repository/` and `models/` packages must not be imported by another module, and inside a module `api/` must not import `repository/` or `models/`, and `service/` must not import `api/`.
