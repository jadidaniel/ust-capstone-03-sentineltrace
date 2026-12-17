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

The module packages are empty by design. A module's `repository/` and `models/` packages must not be imported by another module, and inside a module `api/` must not import `repository/` or `models/`, and `service/` must not import `api/`.
