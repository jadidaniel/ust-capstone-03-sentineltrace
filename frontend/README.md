# SentinelTrace frontend (S0.2 shell)

React 18 + TypeScript 5 single-page app, built with Vite. It talks to the FastAPI backend, which acts as the backend-for-frontend (ADR-002). This package is the shell only: routes, navigation, session handling and accessibility scaffolding. Screens are placeholders.

## Scripts

| Script | What it does |
| --- | --- |
| `npm run dev` | Vite dev server. `/api` is proxied to `http://localhost:8000`. |
| `npm run build` | Typecheck, then production build to `dist/`. |
| `npm run typecheck` | `tsc --noEmit`. |
| `npm run lint` | ESLint with typescript-eslint, `react/no-danger` as an error, and a rule that forbids `innerHTML`, `outerHTML` and `insertAdjacentHTML`. |
| `npm test` | Vitest and React Testing Library. Offline: every test stubs `fetch`. |
| `npm run test:a11y` | axe-core checks on the login page and the shell (`src/a11y`). |

Install with `npm ci`. All dependencies are pinned to exact versions, and `package-lock.json` is committed.

## Routes (TECH_SPEC 8.1)

| Route | Allowed roles |
| --- | --- |
| `/login` | all (sign-in page) |
| `/alerts` | Analyst, Senior Investigator, Compliance Officer |
| `/cases/:id` | same as alerts |
| `/cases/:id/sar/:draftId` | same as alerts (approval is a later screen) |
| `/screening` | same as alerts |
| `/kyc`, `/kyc/:id` | same as alerts |
| `/audit` | Auditor |
| `/admin` | Admin |
| `/platform` | Platform Operator |

Role names come from PRD_v2 section 3. The role-to-screen mapping is in `src/routes/screens.ts`.

## Session handling

- The browser holds only the server-set `HttpOnly` session cookie (ARCHITECTURE 7.1). Nothing is written to `localStorage`, `sessionStorage` or `document.cookie`. A test checks this.
- Every API call uses `credentials: 'include'`.
- `GET /api/v1/auth/session` returns `{ roles, csrfToken }`. The route guard on the signed-in layout calls it before any screen loads.
- A 401 redirects to `/login`. A 404 or network error also redirects to `/login`, with a warning that the sign-in service could not be reached. The app does not crash.
- Sign in is a full page navigation to `/api/v1/auth/login`, not a `fetch`.
- Navigation items are filtered by role for convenience only. The server is authoritative (TECH_SPEC 8.2).

## Decisions

- **UI kit: MUI (Material UI) 9, using the tokens from `ui/theme.py`.** Reason: accessibility is built in (focus handling, ARIA on menus and dialogs), and it covers the tables and dialogs the case screens need. **Provisional until the sponsor confirms.** The alternative in TECH_SPEC section 1 is shadcn/ui.
- **CSRF header: `X-CSRF-Token`.** The token comes from the session response and is kept in module memory only. It is sent on `POST`, `PUT`, `PATCH` and `DELETE`. A meta tag was rejected because the Vite dev server cannot inject one, and the BFF would have to rewrite the HTML shell.
- **Routing: code-based TanStack Router** (no generated route tree, no router plugin). Revisit if the route count grows.
- **Sign-in control:** an anchor styled as a button, so it navigates natively. It has link semantics.

## Generated client (not yet)

The API client in `src/api/client.ts` and `src/api/session.ts` is **hand-written and temporary**. TECH_SPEC section 3 and section 1 say the client should be generated from the backend's OpenAPI document. Generation starts once the backend exposes stable schemas. Until then, add to the client only what the shell needs, and replace it with the generated client when that exists.

## Not in this package yet

- Screens (the placeholders are not built).
- Generated API client.
- Playwright and end-to-end journeys (TEST_STRATEGY section 2).
- Colour-contrast checks in a real browser. jsdom does not compute colours, so the axe run disables `color-contrast`.
- The frontend CI job.
- Security headers and CSP. The backend sends them on every response (TECH_SPEC 3). The Vite dev server does not.
