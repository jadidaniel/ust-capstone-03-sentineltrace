# ADR-002: React + TypeScript SPA with the backend as BFF

Status: Accepted · Date: 2026-12-16

## Context
Streamlit suits the prototype, but a case-management product needs routing, role-aware screens, a diff view for SAR versions, accessibility to WCAG 2.1 AA and a typed API client. Its session model is also weak for multi-user production. The capstone PRD kept Streamlit as the MVP choice; the production decision supersedes it for production scope.

## Decision
Build the user interface as a React + TypeScript single-page application (Vite, TanStack Query and Router, a generated API client). The FastAPI backend also serves as the backend-for-frontend: it runs the OIDC flow, holds the server-side session, and sets an `HttpOnly`, `Secure`, `SameSite=Strict` cookie. The browser never holds a token. Model calls stay in the Python gateway (CLAUDE.md rule).

## Consequences
- Two languages and two build pipelines; the team needs frontend skills (one frontend engineer in the plan).
- No second server runtime for the UI and no second auth hop.
- Streamlit is retired after the React screens reach parity on the prototype's acceptance list.
- The UI stays free of model code: it calls the API and never a model.

## Alternatives considered
- **Keep Streamlit:** simpler, but weak routing, session and accessibility for multi-user production.
- **Next.js with its own server:** adds a second runtime and a second session layer. Rejected.
- **Angular:** comparable, but the team's skills and the plan favour React.
