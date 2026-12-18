# Running the dev identity provider (Keycloak)

Version 0.1 · 2026-12-18 · Status: written, **not run against a live Keycloak**. Companion to `identity-setup.md` (checklists and client questions), PRD_v2 FR-SEC-01 to FR-SEC-07, ADR-002.

The decision is an open-source provider: Keycloak (Apache 2.0, OIDC, self-hostable in a customer VPC or on-prem). The BFF code is provider-neutral (any OIDC discovery document works); Keycloak is the one we test the shapes of and develop against.

## What is untested

No Docker host was available when this was written. The compose file and the realm export have not been started, and the sign-in flow has not been run against a real Keycloak. What is tested: the whole flow against a fake provider, and the client against recorded-shape fixtures of Keycloak's discovery document, token response and ID token claims (`backend/tests/identity/`). The image tag below was chosen from memory of the release list and has not been pulled. First start is the test: check the tag exists, that the realm imports, and run section 3.

## 1. Start it

- Compose file: `docker-compose.idp-dev.yml` (repo root). Image `quay.io/keycloak/keycloak:26.4.0`. Published on `127.0.0.1:8080` only; dev server and H2 database. Not for production.
- Realm: `infra/keycloak/sentineltrace-dev-realm.json`, imported at start. Realm `sentineltrace-dev`; confidential client `sentineltrace-bff` (standard flow only, PKCE S256 required, no implicit or password grant, exact redirect URIs); realm roles `analyst`, `officer`, `admin`, `auditor`; synthetic users `dev-analyst`, `dev-officer`, `dev-admin`, `dev-auditor` and `dev-norole` (no role). A mapper puts the realm roles in the ID token as a flat `roles` claim.
- Secrets are not in the repo. The realm file holds `${KEYCLOAK_BFF_CLIENT_SECRET}` and `${KEYCLOAK_DEV_USER_PASSWORD}` placeholders that Keycloak fills from the container environment. Put three values in a git-ignored env file (`.env.idp-dev` is covered by `.env.*` in `.gitignore`): `KEYCLOAK_ADMIN_PASSWORD`, `KEYCLOAK_BFF_CLIENT_SECRET`, `KEYCLOAK_DEV_USER_PASSWORD`. Compose refuses to start if one is unset.

```
docker compose -f docker-compose.idp-dev.yml --env-file .env.idp-dev up -d
```

## 2. Point the backend at it

The backend reads the client secret from a file, never from a variable. Write the same secret value to a git-ignored file and name it in `OIDC_CLIENT_SECRET_FILE`.

| Variable | Dev value |
| --- | --- |
| `OIDC_ISSUER` | `http://localhost:8080/realms/sentineltrace-dev` |
| `OIDC_CLIENT_ID` | `sentineltrace-bff` |
| `OIDC_CLIENT_SECRET_FILE` | path to the secret file |
| `SESSION_KEY_FILE` | path to a file with 32+ random bytes |
| `PUBLIC_BASE_URL` | `http://localhost:5173` (the Vite dev origin; the browser origin the app is served from) |
| `OIDC_TENANT_SLUG` | the tenant row's slug (sign-in is off until set) |
| `OIDC_ROLE_CLAIM` | `roles` (default) |
| `OIDC_ROLE_MAP_FILE` | optional JSON `{"idp-value": "app_role"}`; default is analyst, officer to compliance_officer, admin, auditor |
| `OIDC_AUTO_PROVISION` | `true` in dev only: creates a user and their mapped roles at first sign-in. Default `false`: an unknown user is refused |
| `OIDC_DISCOVERY_URL` | only if the backend reaches Keycloak at a different address than the browser (for example a container host name); the document's `issuer` must still equal `OIDC_ISSUER` |
| `SESSION_IDLE_MINUTES` | idle timeout, default 30; the 8 h absolute limit is fixed |

Run the backend (`uvicorn app.main:create_app --factory --port 8000`) and the frontend (`npm run dev`). Vite forwards `/api/v1/auth/*` unchanged. Use `localhost`, not `127.0.0.1`, so the origins match the realm's redirect URIs. The session cookie is `Secure`; Chrome and Firefox accept it on `http://localhost`, Safari does not.

## 3. Check it by hand

1. Open `http://localhost:5173/login`, press Sign in, sign in as `dev-officer`. You return to the app and the header reads "Signed in as: Compliance Officer".
2. As `dev-norole` (or a user with no mapped role and auto-provision on): sign-in fails with a generic message; the audit chain has `sign_in_failed`.
3. Sign out: the browser visits Keycloak's logout page and returns to `/login`; the chain has `sign_out`.
4. Browser tools: the cookie `st_session` is HttpOnly, Secure, SameSite=Strict; no token in storage or URLs.
5. Wait past the idle time (set `SESSION_IDLE_MINUTES=1` to try it): the next call returns 401 and the app goes to `/login`.

## 4. How roles work

The claim only matches or provisions the user. Roles are read from the database on every request (FR-SEC-02), so removing a role signs the user out at their next call. A user already in the database keeps the roles stored there; a role change in Keycloak does not reach an existing user until an administrator changes the database (a sync-on-login option is not built). An unmapped Keycloak role, including Keycloak's own `default-roles-*`, grants nothing.

## 5. Known limits

- The session is a signed cookie, not a server-side record. Sign-out clears it in the browser and ends the Keycloak session; a copy of the cookie stolen before sign-out would stay valid until the idle timeout or the 8 h limit. A server-side session table (with revocation) is the fix and needs a migration.
- Re-authentication for sensitive actions (FR-SEC-05, `max_age`) and back-channel logout are not built.
- No rate limit on `/auth/*` yet; failed sign-ins are audited only after the sign-in cookie and state check pass, so an anonymous caller cannot fill the audit chain.
- Production needs HTTPS for the issuer and `PUBLIC_BASE_URL` (settings refuse `http://` when `ENVIRONMENT=prod`), a production Keycloak (not `start-dev`, external database, its own hostname and TLS), a real client secret delivered as a mounted file, and exact production redirect URIs in the client.
