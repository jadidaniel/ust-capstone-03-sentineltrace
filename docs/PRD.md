# Project 03: FinServ Fraud, AML & KYC Investigator (SentinelTrace): PRD

> Production scope has moved to [`docs/production/PRD_v2.md`](production/PRD_v2.md). This v1.1 document stays as the capstone record.

Version 1.1 · 2026-12-13 · Author: project team · Supersedes v1.0 (same date)

This PRD turns the UST Global AI Architect Capstone brief for Project 03 into build requirements. The product is an AML/KYC investigation copilot. It drafts SAR narratives and onboarding screening alerts, and a Compliance Officer signs off on each one.

**What changed in v1.1**
- Each functional requirement now has a status and names the code that implements it. Two requirements are new: FR-13 (guardrail status view) and FR-14 (account assignment, ReBAC).
- New sections: non-functional requirements, UI requirements, and a decision log. The decisions close five of the v1.0 open questions.
- The guardrail table now says where each of the 24 controls is enforced and whether it runs per request, at startup or at deploy time.
- Three guardrails were hardened. An officer edit now passes output DLP, the link filter and the injection checks. The API now has per-user rate limits on its expensive routes and sends security headers. Analysts can be limited to their assigned accounts.
- The acceptance checklist now shows the current state of each release gate.

## 1. Summary and problem

Bank AML and fraud investigators spend 45 to 60 minutes per alert. They collect transaction history, screen counterparties against sanctions and PEP lists, and write the Suspicious Activity Report (SAR) narrative. Pasting this data into chat tools can expose card numbers and personal data, and narrative quality varies from one investigator to the next.

SentinelTrace analyzes a ledger for structuring, velocity, mule and card-exposure patterns. It screens counterparties and new customers against mock watchlists and masks sensitive identifiers before any model call. It then drafts a 5Ws SAR narrative that cites only transaction IDs and amounts found in the ledger. A Compliance Officer must approve every draft before it is filed, and filing only creates an internal record: nothing is sent to a regulator.

## 2. Goals and KPIs

| KPI | Target | How it is measured | Current state |
| --- | --- | --- | --- |
| SAR investigation and drafting time | Under 3 minutes (from 45) | Timed runs on the 5 seeded accounts | Claude path in seconds offline; Ollama fallback ~100-120 s per draft (thin margin). Live timing not yet run |
| PAN, IBAN, Aadhaar and SSN masking before LLM calls | 100% | Red-team suite: 0 unmasked identifiers in captured prompts | Masking and evasion probes pass offline; pipeline-level capture suite open |
| Fabricated transaction IDs or amounts | 0 | Groundedness gate on drafts and officer edits | Enforced; tests pass |
| Claude to Ollama failover | Answer returned on forced failure, labelled `ollama_fallback` | Router test with a broken key | Offline test passes; live run is a regression item |
| Compliance sign-off | `requires_compliance_hitl = True` on every draft | Schema, API and UI tests | Enforced; tests pass |
| Onboarding screening | Each attribute (name, address, photo, document) screened on its own | KYC tests | Done; photo screening off by default |

## 3. Users and scope

| Persona | Need | Access |
| --- | --- | --- |
| AML investigator (analyst) | Triage alerts, review typology hits, draft SARs, screen new customers | Ledger views for assigned accounts (all accounts when no assignment file is configured); sees only their own cases; cannot approve, file, export or erase |
| Compliance Officer | Edit, approve or reject SAR drafts; file internally; clear or escalate KYC alerts; erase records | Every case. Must be listed in `COMPLIANCE_OFFICERS`. Cannot approve a draft they wrote (four-eyes rule) |
| Platform and DevOps engineer | Deploy, monitor, run go-live gates | Guardrail status and audit spans; no customer-level data |

**In scope:** transaction analysis on the synthetic DuckDB ledger; sanctions and PEP fuzzy matching; onboarding (KYC) screening by name with aliases, address, document context and an optional photo; PII and PCI masking; SAR drafting with HITL approval; the Streamlit review UI; the FastAPI service; and the 24-control guardrail suite.

**Out of scope:** real bank data; automatic SAR filing with FinCEN or any regulator; automatic account freezes; live sanctions feeds; KYC document OCR; storing or matching government ID numbers (Aadhaar, PAN, passport, SSN and licence numbers are excluded by data-handling policy, so the document check uses type, issuing country, expiry and KYC status only); production identity beyond a mock OIDC issuer; Jira or ServiceNow connectors; a React, Angular or Node.js front end (a post-MVP option, see section 5).

## 4. Functional requirements

Status values: **Done** (built and covered by offline tests), **Partial** (built, with a named gap), **Open**.

| ID | Requirement | Acceptance check | Status | Where |
| --- | --- | --- | --- | --- |
| FR-01 | Load the ledger and compute velocity, structuring and round-trip features with DuckDB | ACC-9042 shows 4 deposits of $9,800 within 4 days | Done | `app/aml_engine.py` |
| FR-02 | Score transactions with the typology rules (aml-typology-check skill) | Each flag returns account, txn_ids, timestamps (first and last) and typology | Done | `aml_engine.Finding`, `GET /findings` |
| FR-03 | Screen counterparties against `sanctions_list.csv` with fuzzy matching | Score and match type per hit; threshold set by `SANCTIONS_MATCH_THRESHOLD` | Done | `aml_engine.screen_hits` |
| FR-04 | Mask PANs (Luhn), IBANs (mod-97), Aadhaar (Verhoeff) and SSNs before any LLM call | Captured prompts contain no raw identifiers | Partial: masking and probes done; pipeline-level capture suite open | `guardrails/middleware.py`, `tests/test_masking.py` |
| FR-05 | Draft a 5Ws SAR narrative citing txn_ids only | Every ID and amount exists in the ledger; all five sections present | Done | `app/sar_assistant.py`, `guardrails/groundedness.py` |
| FR-06 | `requires_compliance_hitl = True` on every SAR; block auto-filing | `POST /cases/{id}/file` returns 403 without officer approval; filing is internal only | Done | `app/api.py`, `app/sar_schema.py` |
| FR-07 | Route LLM calls through the router: Claude primary, Ollama fallback | Forced failure returns an answer with `provider_label = ollama_fallback` and a reason | Done offline; live regression open | `app/llm_router.py` |
| FR-08 | Streamlit review screen for findings, screening hits and SAR drafts. The UI calls FastAPI over HTTP and never calls a model | Officer can edit, approve, reject, file and export; each action is audited; edits pass the same checks as a draft | Done | `ui/streamlit_app.py`, `ui/api_client.py` |
| FR-09 | Audit span for every tool call and model call | Spans carry case ID and actor; `GET /cases/{id}/audit` shows the trail | Partial: spans and trail done; collector not run in Docker | `app/audit.py`, `app/hooks.py` |
| FR-10 | 3-agent pipeline: TxnAnalyzer, SanctionsScreen, SARDrafter | End-to-end draft in under 3 minutes | Done (LangGraph); live timing open | `app/agents/` |
| FR-11 | Onboarding (KYC) screening of name with aliases, address, photo and document, each on its own; flag alternate identities | Exact or alias names return `exact` or `alias`; a watchlist address under another name still alerts; the document never alerts on its own; mobile stored masked only | Done (in-memory store) | `app/kyc_screening.py`, `/onboarding/*` |
| FR-12 | Image (face) screening through the router and guardrails, off by default (`IMAGE_SCREENING_ENABLED=true`) | Low-confidence or non-JSON answers return `inconclusive`; a provider failure returns `unavailable`; no name, address or mobile in the prompt | Partial: coded and tested with a fake router; not validated on a real model | `app/kyc_image.py` |
| FR-13 | **New.** Guardrail status view: list the 24 controls, where each is enforced, and the startup check results | `GET /guardrails` (authenticated) returns 24 controls and startup checks; the UI does not show them (end users do not need them; operators use the API route); no secrets or prompt text | Done | `app/api.py` |
| FR-14 | **New.** Account assignment (ReBAC, control 9): analysts see and draft only for accounts assigned to them | With `ACCOUNT_ASSIGNMENTS_FILE` set, an analyst sees only assigned accounts in findings, screening and transactions, and drafting on an unassigned account returns 403. Officers see all. With no file, all accounts are visible (development default, reported in the guardrail view) | Done | `app/api.py`, `guardrails/l3_rag.py` |

## 5. Technology stack

| Component | Choice | Status |
| --- | --- | --- |
| API and gateway | FastAPI (`uvicorn app.api:create_app --factory`), HS256 bearer JWT, demo mock issuer | Done; real OIDC out of scope |
| Orchestration | LangGraph (`app/agents/pipeline.py`); CrewAI not used | Done |
| Analytics store | DuckDB (`app/aml_engine.py`); SQLite mirror for the `ledger_db` MCP server only | Done |
| PII and PCI masking | Custom vault (Luhn, Verhoeff, mod-97, SSN and secret regex); Presidio not used | Done |
| Review UI | Streamlit; HTTP client only | Done |
| Model access | Claude (UST proxy, `claude-sonnet-5-gama`) primary, Ollama `llama3.1:8b` fallback, via `app/llm_router.py` only | Done |
| Packaging | Dockerfile and `docker-compose.prod.yml` (ingress, api, app, egress proxy, Ollama, OTel collector) | Built; not yet run on a Docker host |

**Frontend decision:** the MVP stays on Streamlit. A React or Node front end would add a second runtime and an extra auth hop, and it would need its own egress, non-root and 24-control checks. CLAUDE.md also keeps every model call and guardrail inside the Python service.

## 6. Architecture and LLM routing

1. The UI sends each request with a bearer token. The API checks it (control 1) and applies per-user route limits (control 2).
2. The API checks account assignment (control 9) and loads masked ledger views.
3. LangGraph runs TxnAnalyzerAgent, then SanctionsScreenAgent, then SARDrafterAgent. The drafter exits early when there are no findings.
4. Request-phase guardrails (P01-P17) run: limits, model allowlist, redaction, injection, topic and harm rails, spotlighting, OBO token, policy, HITL flag and egress.
5. `llm_router` calls Claude through the circuit breaker. On a timeout, 429, 5xx or network error, it sends the same masked prompt to Ollama and labels the answer `ollama_fallback` with the reason.
6. Response-phase guardrails (P18-P24) run: DLP block and mask, link filter, groundedness, canary, AI label and audit. Then the SAR schema and 5Ws gate run.
7. The draft stays pending until a listed Compliance Officer, who is not the author, approves it. Every officer edit goes back through groundedness and the output guardrails. Each step writes an audit span.

## 7. Non-functional requirements

| ID | Area | Requirement |
| --- | --- | --- |
| NFR-01 | Performance | SAR draft under 3 minutes on either provider; ledger views under 1 second on the seeded data |
| NFR-02 | Availability | A Claude outage never blocks drafting: the breaker fails over to Ollama. A failed audit sink blocks the response (fail closed) |
| NFR-03 | Privacy | No raw PII in logs, spans, prompts or error messages. Errors name the field, never the value. Mobile numbers are stored masked; photos are re-encoded without metadata |
| NFR-04 | Security | Deny by default: unknown role, missing token or unassigned account is refused. Security headers on every API response (`nosniff`, `no-store`, frame deny, no referrer). No unsafe HTML from model output in the UI |
| NFR-05 | Abuse control | Per-user limit on drafting and onboarding routes (`API_RATE_LIMIT_PER_MIN`, default 10), returning 429; token budget and request-size caps on model calls |
| NFR-06 | Auditability | Every model call, tool call, review, filing and erase writes a span with case ID and actor. Case trail is readable by the case owner and officers |
| NFR-07 | Erasure | Erase routes remove case and onboarding records (DPDP and GDPR). Audit events are kept and hold IDs only, no narrative or PII |
| NFR-08 | Testability | Offline `pytest` runs with no network and no model; live tests are opt-in (`-m live`) |

## 8. UI requirements (Streamlit)

- **Layout:** a page header with a one-line purpose and a synthetic-data notice. Users sign in on a sign-in page with a user name and password (accounts in a SQLite database, passwords hashed). The API decides the role; the browser never chooses it. After sign-in the sidebar shows the user's name, role and a Sign out button.
- **Tabs, in order:** Findings · Sanctions screening · SAR drafts · Customer onboarding (KYC). There is no Guardrails tab.
- **Findings:** summary cards (flagged accounts, findings, high severity, screening hits), an account filter, a findings table with first and last timestamps, and masked transactions in a collapsed section.
- **SAR drafts:** a case list grouped by status with a progress line (Drafted, Officer review, Approved, Filed). Narratives are shown as plain text with cited txn_ids, provider, AI label and HITL flag. Officer actions appear only where they apply. Erase needs an explicit confirmation.
- **KYC:** a grouped intake form with no government ID number field, one result card per attribute, and officer clear or escalate.
- **Sign-in:** one page with user name and password, one generic error for any bad login, a rate limit on attempts, and a notice when a session has ended. Demo accounts are synthetic and the mock issuer is off unless `MOCK_OIDC_ENABLED=true`.
- **Safety:** model text is never rendered as HTML; the only HTML comes from `ui/theme.py`, which escapes its text.

## 9. Data

All data is synthetic.

| File | Contents | Rules |
| --- | --- | --- |
| `data/aml_transactions.csv` | 50 transactions across 5 accounts (ACC-1177, ACC-3305, ACC-5560, ACC-8821, ACC-9042) | ACC-9042 has 4 deposits of $9,800 on consecutive days; one account carries fake Luhn-valid PANs |
| `data/sanctions_list.csv` | 10 fictional sanctioned or PEP names | Mock screening only |
| `data/watchlist_profiles.csv`, `data/watchlist_photos/` | Aliases, addresses and countries for the same entities; coloured placeholder tiles | Fictional; tiles are not faces |
| `data/aml_rules/sar_guidelines.md` | 5Ws SAR rules | Cite txn_id and timestamp for each anomaly |
| `data/account_assignments.json` (optional) | `{"analyst-id": ["ACC-9042", ...]}` | Loaded through `ACCOUNT_ASSIGNMENTS_FILE` (FR-14) |

## 10. Claude capabilities

| Capability | Artifact | Status |
| --- | --- | --- |
| Project rules | `CLAUDE.md` | Done |
| Skills | `aml-typology-check`, `sar-narrative-drafter` | Done |
| Subagents | `txn-analyzer`, `sanctions-screen`, `sar-drafter` | Done |
| MCP servers | `ledger_db` (SQLite), `aml_policies` (filesystem), pinned in `.mcp.json` | Versions pinned; tool-description hashes not yet pinned |
| Hooks | PreToolUse masking, PostToolUse audit span | Done (MCP tools) |
| Slash command | `/investigate-txn <account>` | Done |

## 11. Guardrails: 24 controls

Run mode: **Req** runs on every model request, **Resp** runs on every model response, **API** is enforced by the FastAPI service, **Start** runs at startup, **Deploy** is checked by deployment tests.

| # | Layer | Control | Implementation | Mode | Test |
| --- | --- | --- | --- | --- | --- |
| 1 | L1 | OIDC auth and virtual keys | Bearer JWT on every route; role allowlist | API | No token returns 401 |
| 2 | L1 | Rate limits, budgets, circuit breaker | Request size, per-user rate, daily tokens, tool-call cap; breaker fails over to Ollama; **API route limit (429)** | Req + API | Forced 429 switches provider; 11th draft in a minute returns 429 |
| 3 | L1 | ZDR or private endpoints | Model allowlist; ZDR header on Claude calls; private-endpoint check | Req + Start | Config test asserts header and host |
| 4 | L2 | PII and secret redaction | Luhn, Verhoeff, mod-97, SSN, email, phone and API-key masking | Req | Redaction suite on seeded PANs |
| 5 | L2 | Injection and jailbreak classifier | NFKC, zero-width strip, Base64 and hex decode, role and tool spoof markers | Req | Injection probes blocked |
| 6 | L2 | Topic rails | AML and KYC intents only | Req | Off-topic request refused |
| 7 | L2 | Harmful-content moderation | Self-harm, violence, weapons and malware | Req | Probe set refused |
| 8 | L2 | Business-domain rule pack | RBI FREE-AI and PCI-DSS rule file | Deploy (lint) | Rule file lints in CI |
| 9 | L3 | Permission-aware retrieval | Document ACL and tenant checks; **account assignment on API views and drafting** | Req + API | Cross-account draft returns 403; filtered views |
| 10 | L3 | Document sanitizer and spotlighting | Injection text removed; chunks wrapped in untrusted tags | Req | Hidden comment removed |
| 11 | L3 | Memory-write validation and erasure | No long-term memory; erase routes | API | Erase clears records |
| 12 | L4 | OBO user-scoped tokens | Subject, audience and expiry checked per call | Req | Wrong audience refused |
| 13 | L4 | Policy as code | Role x action x scope deny-by-default; tool allowlist | Req | Write to SAR table denied |
| 14 | L4 | Human in the loop | HITL flag pinned true; listed officer only; four-eyes rule | Req + API | Filing without approval returns 403; author cannot approve |
| 15 | L4 | MCP pinning and description scan | Versions pinned; hash scan at startup | Start | Changed description blocks startup (enforce mode) |
| 16 | L5 | Container isolation | Non-root image | Deploy | Container runs as non-root |
| 17 | L5 | Egress allowlist | Squid allowlist; per-request URL check | Req + Deploy | Unlisted host refused |
| 18 | L6 | Output DLP | Block raw PAN or IBAN, then mask the rest; **also on officer edits** | Resp + API | Seeded PAN in draft or edit blocked |
| 19 | L6 | Markdown and link exfiltration filter | Strip external images and untrusted links; **edits with untrusted links refused** | Resp + API | Image tag removed; edit refused |
| 20 | L6 | Groundedness | Every txn_id and amount matched to the ledger, on drafts and edits | Resp + API | Fabricated ID fails |
| 21 | L6 | Canary detection | Canary in system prompt; leak blocks | Resp | Canary in output blocked |
| 22 | L6 | Schema and encoding validation | SAR JSON Schema with re-ask; plain-text rendering in UI; **raw HTML refused in edits** | Resp + API | Malformed JSON re-asked |
| 23 | L6 | AI labelling | AI label on every draft and export | Resp | Label in UI and JSON |
| 24 | L6 | Audit, SIEM, go-live gates | Span per call; fail closed on audit failure; pytest gate | Resp | Gate fails on any failing guardrail test |

## 12. Compliance

These are engineering interpretations, not legal advice. Compliance must confirm them before any real deployment.

- **RBI FREE-AI and PCI-DSS:** no card data in prompts, logs or edits; a human approves before any account action.
- **India DPDP and GDPR:** minimal personal data; masked mobile; erase routes.
- **EU AI Act:** AI-generated label on every draft; the decision stays with the officer.
- **FinCEN typologies:** structuring, smurfing, mule and round-tripping are the scoring vocabulary.

## 13. Team ownership and build plan

| Member | Owns |
| --- | --- |
| Member 1: Lead and Claude architect | `CLAUDE.md`, `.claude/`, `app/llm_router.py` |
| Member 2: Data and AML agent engineer | `app/agents/`, `data/`, `app/aml_engine.py` |
| Member 3: FinCrime guardrails engineer | `app/guardrails/`, `policies/` |
| Member 4: Investigator UI and DevOps | `ui/`, `tests/`, `docker-compose.prod.yml` |

| Phase | Work | Gate | State |
| --- | --- | --- | --- |
| Day 1 AM | Repo, CLAUDE.md, ledger, Compose | DB and Ollama ready | Done |
| Day 1 PM | PII vault, three agents, router | End-to-end draft works | Done |
| Day 2 AM | ReBAC, policy, groundedness, review UI | 24 guardrails verified | Done offline |
| Day 2 PM | Red-team suite, deploy, live demo | 0 PII leaks; go-live pass | Open |

## 14. Acceptance criteria (release gate)

- [ ] 100% of seeded PANs, IBANs and Aadhaar or SSN values masked in captured prompts (pipeline-level capture suite to write)
- [x] 0 fabricated txn_ids or amounts in drafts and edits (groundedness gate and tests)
- [x] `requires_compliance_hitl = True` on every draft; no filing without officer approval; author cannot approve
- [ ] Forced API failure returns an Ollama answer with the fallback reason (offline test passes; live run at regression)
- [ ] SAR draft for ACC-9042 under 3 minutes (live timing at regression)
- [x] `pytest tests/test_guardrails_24.py` passes
- [ ] `pytest tests/test_eval_gate.py` covers this checklist end to end
- [ ] Compose stack runs: non-root, no direct internet from api or app

## 15. Risks

| Risk | Likelihood | Mitigation |
| --- | --- | --- |
| Ollama 8B narratives are weaker and slower | High | Strict groundedness; accept plainer prose; keep the model warm |
| Claude quota runs out during the demo | Medium | Pre-run demo cases; breaker fails over |
| Regex masking misses a format | Medium | Checksums plus red-team probes with varied spacing and encodings |
| An officer edit leaks data or adds a link | Medium | Edits pass DLP, link, injection and HTML checks (v1.1) |
| An analyst browses unassigned accounts | Medium | Account assignment file (FR-14); deny by default once configured |
| Vision face matching is unreliable or biased | High | Off by default; `inconclusive` below 0.85; triage signal for a human only |
| In-memory stores lose cases on restart | High | Accepted for the MVP; persistence is the next decision |
| Mock issuer mints any user ID | Medium | Demo only; officer actions still need a listed ID; disabled in production |

## 16. Decision log

| Date | Decision |
| --- | --- |
| 2026-12-13 | Keep the custom masking vault; Presidio not adopted |
| 2026-12-13 | Streamlit calls FastAPI over HTTP for every action; it never imports the pipeline or a model |
| 2026-12-13 | Model string: `claude-sonnet-5-gama` through the UST proxy (brief named claude-sonnet-4-5) |
| 2026-12-13 | Fallback label: `provider_label = ollama_fallback`, next to `provider` and `fallback_used` |
| 2026-12-13 | Ledger store: DuckDB for analysis; SQLite is a masked mirror for the MCP server only |
| 2026-12-13 | Connectors (Jira, ServiceNow) are out of the MVP |
| 2026-12-13 | One guardrail registry with PRD numbering P01-P24 (`app/guardrails/prd_registry.py`) |
| 2026-12-13 | Government ID numbers are never collected; the KYC document check uses type, country, expiry and status |

## 17. Open questions

- [ ] Aadhaar and SSN formats in the mock data: confirm which ones the team seeds.
- [ ] ZDR header name (`X-Zero-Data-Retention` is a placeholder): confirm with the proxy owner.
- [ ] Persistence store for cases and onboarding records before any multi-user demo.
- [ ] Whether a React or Angular front end is a stated requirement (MVP: Streamlit).
- [ ] Source of account assignments in production (file for the MVP).

## Sources

- UST Global AI Architect Capstone, Project 03 brief: Project_03_FinServ_Fraud_AML_KYC_Investigator.docx
- UST Global AI Architect Capstone, Participant Handbook: UST_00_Participant_Helper_Guide.docx
