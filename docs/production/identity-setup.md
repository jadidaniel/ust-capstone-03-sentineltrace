# Identity provider setup (OIDC) for MVP-0

Version 0.1 · 2026-12-16 · Status: draft, pending client IT answers · Companion to `PRD_v2.md` (FR-SEC-01 to FR-SEC-07), `ARCHITECTURE.md` section 7.1 and `TECH_SPEC.md` section 9.

Purpose: let sprint S0.1 start the OIDC work (`identity` module, BFF login, role mapping) before the client has chosen a provider. This document does not select a vendor. The client's identity provider is an open decision (PRD_v2 section 12; roadmap section 5, "OIDC identity provider (non-production)", needed by S0.1, owner Client IT).

Target flow (ARCHITECTURE 7.1): the SPA redirects to the IdP; the BFF runs authorization code with PKCE as a confidential client, validates the ID token (issuer, audience, signature, expiry, nonce), and holds the session. The browser holds only an `HttpOnly`, `Secure`, `SameSite=Strict` cookie.

## 1. Questions for client IT

Answers to these close the S0.1 dependency. Record each answer with the date and the name of the person who gave it.

1. **Product and tenant.** Which identity product and tenant will SentinelTrace use for non-production, and which for production? Is there an existing tenant we can join?
2. **PKCE for a confidential client.** Does the product support the authorization code flow with PKCE (S256) for a confidential client that also authenticates with a client secret? Can PKCE be required for this client?
3. **Groups claim.** What is the claim name (for example `groups`), and is it a list of group names, group IDs, or both? Is it in the ID token, or only from the userinfo endpoint? What happens when a user has many groups (overage or truncation)? What is the `aud` value for the ID token?
4. **Role-to-group mapping.** Which groups exist for the six roles (Analyst, Senior Investigator, Compliance Officer, Admin, Auditor, Platform Operator)? Who owns each group? Can a user hold two roles, and is the Compliance Officer group limited to listed officers?
5. **Token and session lifetimes.** What are the access token, ID token and refresh token lifetimes? What is the maximum session length and the idle timeout (FR-SEC-07)? Can the IdP force a fresh sign-in after a set age (`max_age` or equivalent), for the 15-minute re-authentication window (FR-SEC-05)?
6. **MFA policy.** Is MFA required for every role, and is a phishing-resistant method required for Compliance Officer and Admin? Where is the policy set, and who can change it?
7. **Redirect URIs.** What exact redirect and post-logout URIs are allowed for development and staging? Are `localhost` URIs allowed in non-production?
8. **Non-production registration.** Is a separate non-production application registration available, with synthetic test users only? Can it be separate from production in every way (client, users, groups)?
9. **Logout and revocation.** Does the product support RP-initiated logout and back-channel logout? Can an administrator revoke a user's sessions at once? How quickly does a removed group take effect (required: a removed role forces sign-out, FR-SEC-02 and FR-SEC-07)?
10. **Client secret ownership.** Who owns client secret rotation: the client IT team or SentinelTrace? What is the rotation interval, the notice period, and the delivery route (for example a secrets manager or a mounted file)?

## 2. Development setup options

### 2.1 Option A: local OIDC provider (recommended for developers)

Use a local Keycloak container, or any OIDC-compliant local provider. It is for developers only and is not a client decision. The default test run does not need it (TECH_SPEC section 11: the IdP sits behind an interface with a fake used by default).

Checklist:

- [ ] Run the Keycloak container at a pinned version `<keycloak-version>`, bound to localhost port `<dev-idp-port>`. Admin credentials come from a local, git-ignored file.
- [ ] Create a dev realm `<dev-realm>`.
- [ ] Create a confidential client `<dev-client-id>`: client authentication on, standard flow on, PKCE method S256 required.
- [ ] Add redirect URI `http://localhost:<bff-port>/api/v1/auth/callback` and a post-logout URI. No wildcards.
- [ ] Add a group-membership mapper: token claim name `groups`, full group path off, added to the ID token.
- [ ] Create six groups, one per role. Group names are `<group-name-per-role>` placeholders until the group decision is made (section 4).
- [ ] Create synthetic users only (for example `<dev-user-analyst>`), one per role, plus one user with no group. Use generated passwords kept in a local, git-ignored file.
- [ ] Create a second confidential client `<dev-other-client-id>` for the wrong-audience test.
- [ ] Set a short access token lifetime for the dev realm (for example `<short-token-lifetime-s>`) so the expiry test can run in real time.
- [ ] Store the client secret in a local secret file `<local-secret-path>`, git-ignored, and mount it into the BFF.
- [ ] Check the discovery document at `<OIDC_ISSUER>/.well-known/openid-configuration` and the JWKS URI it lists.
- [ ] Confirm that `.env`, the secrets folder and any `*.secret` files are in `.gitignore`.

### 2.2 Option B: fake issuer for default tests

A fake issuer in `tests/` signs tokens with a test key and can produce expired, wrong-audience, bad-nonce and unknown-group tokens on demand. The default `pytest` run uses it. Option A is used only for sign-in checks against a real provider. Any live check should carry a marker (for example `oidc_live`), and the marker name is proposed, not yet agreed.

### 2.3 Environment variables (TECH_SPEC section 9)

| Variable | Dev value (placeholder) | Secret |
| --- | --- | --- |
| `OIDC_ISSUER` | `http://localhost:<dev-idp-port>/realms/<dev-realm>` | no |
| `OIDC_CLIENT_ID` | `<dev-client-id>` | no |
| `OIDC_CLIENT_SECRET_FILE` | `<local-secret-path>` | yes (file) |
| `SESSION_KEY_FILE` | `<local-session-key-path>` | yes (file) |

Gap: TECH_SPEC section 9 has no variable for the group-to-role mapping. Propose adding one (for example `OIDC_ROLE_GROUP_MAP_FILE`) and record it in the next TECH_SPEC revision. No name is final.

## 3. Test plan: OIDC checks against the dev provider

Source checks are from `TEST_STRATEGY.md` section 4.5 (FR-SEC-01, FR-SEC-02, FR-SEC-03) and ARCHITECTURE 7.1.

| Check | Expected result | What the dev provider must support | Default test (fake issuer) | Live check (Option A) |
| --- | --- | --- | --- | --- |
| State validation | Callback with a missing or altered `state` is refused | Returns `state` unchanged on the redirect | Forged state refused | Real redirect round-trip; altered state refused |
| Nonce | ID token with a missing or wrong `nonce` is refused | Puts the requested `nonce` in the ID token | Wrong and missing nonce refused | Real ID token has the matching nonce |
| Expired token | Expired ID or access token is refused | Configurable short lifetime, or a fixture with a past `exp` | Fixture token with past `exp` refused | Wait past `<short-token-lifetime-s>`; refused |
| Wrong audience | Token whose `aud` is not `OIDC_CLIENT_ID` is refused | Second client `<dev-other-client-id>` in the realm | Wrong `aud` refused | Token from the other client refused |
| Issuer and signature | Token from another issuer or with a bad signature is refused | JWKS endpoint reachable from the BFF | Bad signature refused | Discovery and JWKS fetch succeed |
| Role from groups | Mapped group grants its role; unknown or no group grants no role (FR-SEC-02, FR-SEC-03) | `groups` claim in the ID token | Each role and an unknown group | Synthetic users, one per role, plus a user with no group |
| Forced sign-out (FR-SEC-07) | Session ends after the role is removed | Group change visible at the next refresh; session revocation | Simulated role removal | Remove a test user from a group; session ends at the next refresh |
| Idle timeout (FR-SEC-07) | Session expires after the idle window | No IdP support needed (BFF-side) | Fake clock | Optional |
| No token in browser (FR-SEC-01) | No token in storage or URLs | Standard flow; no implicit flow | UI test | Browser inspection |

Each row maps to a test in `tests/traceability.yaml` once written. The map is updated when the tests exist, not before.

## 4. Not decided

| Item | Why it is open | Decided by | Needed by |
| --- | --- | --- | --- |
| Production identity provider | PRD_v2 section 12; client IT chooses (ARCHITECTURE 8 lists options per platform; ADR-005 is open) | Client IT and security | M2 (roadmap section 5) |
| Client secret storage | Depends on the deployment platform (ADR-005) and the secrets manager. TECH_SPEC requires mounted files | Platform lead and security | Before the first non-production deploy (S0.3) |
| Group names and role mapping | Client has not named the groups (question 4) | Client IT, with the compliance lead | Before S0.1 sign-in test against the client's non-production tenant |

Also depends on answers above: session and idle lifetimes (question 5), re-authentication window (default 900 s in TECH_SPEC), MFA policy (question 6).
