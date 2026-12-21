# SentinelTrace: from capstone to product

Version 0.2 · 2026-12-18 · Status: **decisions agreed; PRD_v2 2.2, ROADMAP 2.1, ADR-005 and ADR-008 updated; no code changed**

Written for: the project team and sponsor. Companion to `PRD_v2.md` and `ROADMAP.md`. Those two documents plan how to *build* a production application. This one asks what *product* we sell, which industry problems it solves, and what that changes in the existing plan.

---

## 1. Where the project stands (review)

### What is strong
| Area | Evidence | Why it matters commercially |
| --- | --- | --- |
| Grounded AI drafting | 5Ws SAR; every txn ID, amount and timestamp checked against the ledger (`sar/service/grounding.py`) | The hardest objection banks raise about GenAI is hallucination in regulatory filings. We have a working answer. |
| Human-in-the-loop by design | `requires_compliance_hitl` pinned by DB constraint, four-eyes, internal filing only | Matches regulator expectations (EU AI Act, RBI FREE-AI, SR 11-7). We can show it in code, not only in policy (competitor claim not yet researched). |
| Guardrails | 24 controls P01-P24 in one registry, masking capture suite with 0 leaks, prompt-injection classifier, SQL guard | Lets a bank's CISO and model-risk team sign off faster. |
| Audit | Hash-chained, fail-closed audit writer | Exam-ready evidence trail. |
| Provider resilience | Claude primary, self-hosted fallback, shared breaker | Answers vendor-lock and outage concerns. |
| KYC | Attribute-level screening, alias/alternate-identity flag, risk rating, periodic review, no ID numbers stored | Privacy-first stance suits India (DPDP) and EU (GDPR). |
| Engineering base | Modular monolith with 14 import contracts, ~800 backend tests, React shell, Alembic migrations | We can extend it without a rewrite. |

### What is missing before anyone can sell it
1. **No real data path.** `ingestion`, `detection`, `screening`, `reporting` and `admin` are empty skeletons (6 lines each). Detection logic lives only in the prototype `app/aml_engine.py` over 50 CSV rows.
2. **No real sign-in.** No OIDC/BFF yet. The composition root fails closed, so nobody can use the production stack.
3. **It only drafts SARs.** But most alerts (commonly cited as 90-95%; cite a source before external use) end with *no* SAR. The product does nothing yet for the bulk of analyst work.
4. **It assumes it is the monitoring system.** Banks already own monitoring tools and will not rip them out. There is no way to take *their* alerts in.
5. **No measured outcome.** No metric shows hours saved, false positives cut or QA quality gained. A buyer will ask for exactly this.
6. **Open blockers:** deployment platform (ADR-005), identity provider, licensed sanctions list, KYC vendor, retention rules.

**Verdict:** the *trust layer* (grounding, guardrails, HITL, audit) is product-grade and is the differentiator. The *workflow and data layer* is still a demo. The plan should build on the first and fill the second.

---

## 2. The industry problems worth solving

Ranked by how much banks pay to solve them today and how well our assets fit.

| # | Problem | Who feels it | Today's cost | Fit with what we have |
| --- | --- | --- | --- | --- |
| P1 | **Alert overload / false positives.** Rule-based monitoring creates huge queues; most alerts are closed as false positives after manual review | AML operations heads | Large L1/L2 teams; backlogs; regulator findings for late reviews | High: findings, grounding and drafting can be pointed at *closing* alerts, not only SARs |
| P2 | **Investigation time and inconsistency.** An analyst gathers data from 5-10 systems, writes a narrative by hand; quality varies | Investigators, QA | Hours per case; QA rework | High: SAR drafter, evidence linking, 5Ws structure |
| P3 | **Explainable, auditable AI.** Regulators allow AI only if it is explainable, governed and human-approved | CCO, Model Risk, CISO | Pilots that never reach production | Very high: our core strength |
| P4 | **Sanctions/name-screening false positives** | Screening ops | Manual discounting of near-names | Medium-high: fuzzy + phonetic + signals already built |
| P5 | **Mule accounts and real-time payment fraud** (UPI, FedNow, Faster Payments, APP scams) | Fraud and AML (FRAML) teams | Fast-moving losses; regulator pressure on reimbursement | Medium: needs network/graph analytics we do not have |
| P6 | **KYC refresh cost** (periodic reviews by calendar, not by risk event) | KYC ops | Repeated outreach to low-risk customers | Medium: periodic review + re-screen built; event triggers missing |

**Recommendation:** lead with **P1 + P2 + P3**, packaged as one product. Add P4 as part of the core. Treat P5 (mule detection, the first add-on) and P6 as expansion modules.

---

## 3. Product positioning

### Proposed product statement
> **SentinelTrace is an AI investigation copilot for financial-crime teams.** It sits on top of the bank's existing monitoring and screening systems, triages each alert, assembles the evidence, and drafts a grounded closure note or SAR that a human approves, with an audit trail a regulator can inspect.

### Key positioning choice: overlay, not replacement
| Option | Pros | Cons |
| --- | --- | --- |
| **A. Overlay copilot (recommended)** on existing TM/screening tools | Short sales cycle; no rip-and-replace; value visible in weeks; small integration surface | Depends on alert export from incumbent tools |
| B. Full monitoring platform (replace Actimize/SAS/Oracle class tools) | Bigger deal size | Years to parity; heavy model validation; crowded market |

We keep our own detection rules (the prototype already has them) as an **optional "starter rules" pack** for smaller institutions (NBFCs, fintechs, payment banks, credit unions) that have no monitoring tool.

### Target customers (in order)
1. **Mid-size banks and NBFCs in India** (RBI FREE-AI, FIU-IND goAML, DPDP; UST's existing relationships). Pain: growing UPI volumes, thin compliance teams.
2. **Fintechs and payment companies** (US/UK/EU) needing a defensible programme fast.
3. **Tier-1 banks** as a copilot for one line of business (e.g. correspondent banking or retail cash), through UST services engagements.

### Differentiators to lead with
1. **Grounded or rejected:** no number in a narrative that is not in the ledger. Demonstrable live.
2. **Proven privacy:** card, IBAN, Aadhaar and SSN masked before any prompt, with a capture suite as evidence; no ID numbers stored.
3. **Human always decides:** enforced in the database, not just policy.
4. **Model-agnostic and deployable on-prem** with a self-hosted fallback model.
5. **Exam-ready audit pack** per case.

---

## 4. Product scope: what changes versus PRD_v2

PRD_v2 stays the engineering base. The product plan **adds** these capabilities and **re-orders** some existing ones.

### 4.1 New capabilities (proposed requirement IDs)

| ID | Capability | Problem | Notes |
| --- | --- | --- | --- |
| FR-TRI-01 | **Alert intake adapter**: take alerts (not only transactions) from external tools by file or REST, with a mapping config per source | P1 | Generic CSV/JSON schema first; vendor-specific mappings as configuration |
| FR-TRI-02 | **Alert triage score** (priority 0-100) with plain-language reasons, from rules + features (history, peer group, prior dispositions). Interpretable model (e.g. gradient-boosted trees with reason codes), **never auto-closes** | P1, P3 | Analyst still decides; score sorts the queue |
| FR-TRI-03 | **Closure-note drafting** for no-SAR outcomes, grounded the same way as SARs | P1, P2 | Biggest time saver: covers 90%+ of alerts |
| FR-TRI-04 | **Case summary / entity 360**: one-page brief of the customer, accounts, linked parties, prior alerts and KYC status | P2 | Reuses findings + KYC records |
| FR-TRI-05 | **Investigation QA sampling**: random and risk-based sample of closed cases to a QA reviewer with a checklist; AI pre-checks the note against the evidence | P2, P3 | Uses the groundedness gate as a QA tool |
| FR-SCR-06 | **Explainable hit discounting**: for each screening hit, show which signals matched (token order, phonetic, DOB/country mismatch) and suggest a disposition reason | P4 | `kyc_nlp.py` already emits `signals` |
| FR-OUT-01 | **Outcome metrics**: time-to-close, alerts per analyst per day, triage precision (how often top-scored alerts become SARs), QA pass rate, AI-edit distance (how much officers change drafts) | All | Needed to prove ROI in a pilot |
| FR-NET-01 *(expansion)* | **Network view and mule-ring detection**: graph of accounts and counterparties, fan-in/fan-out, rapid pass-through | P5 | Module 2 |
| FR-KYC-09 *(expansion)* | **Event-driven KYC review**: trigger review on alert, list change, or behaviour change rather than calendar only | P6 | Builds on FR-SCR-04 |

### 4.2 Re-ordering of existing scope
- **Move ingestion + detection behind the alert intake adapter.** For overlay customers, ingestion means "alerts plus the transactions behind them", not a full ledger.
- **Bring FR-RPT-01 (dashboards) forward** from MVP-3 into the pilot, trimmed to the outcome metrics above. A pilot without metrics cannot be sold on.
- **Push regulator export packages (FinCEN BSA XML, goAML) to after the pilot** unless the first customer needs one; goAML first for India.
- **Keep multi-tenancy in the design now** (tenant ID everywhere, row-level security later), because a SaaS offer depends on it.

---

## 5. Packaging and commercial model (for discussion)

| Edition | For | Contents |
| --- | --- | --- |
| **Core: Investigation Copilot** | All | Alert intake, triage score, entity 360, closure + SAR drafting, HITL approval, audit pack, guardrails, outcome dashboard |
| **Screening+** | Banks with screening backlogs | Explainable hit discounting, list versioning, re-screen on list change |
| **KYC Lifecycle** | Onboarding-heavy institutions | Onboarding screening, risk rating, periodic + event-driven review |
| **Network Intelligence** (first add-on) | Payments / FRAML, UPI-heavy banks | Graph analytics, mule-ring detection |
| **Starter Rules** | Institutions with no TM tool | Typology rule pack + ingestion |

**Deployment options:** customer VPC / on-prem is the default (decision 5). Single-tenant managed SaaS for fintechs later; multi-tenant SaaS after that.

**Pricing ideas:** annual licence by alert volume band, plus implementation services (fits UST's delivery model). Model token cost passed through or capped per tenant (FR-AI-04 already plans budgets).

---

## 6. Phased product roadmap

This overlays the existing MVP-0 to MVP-3 sprints; it does not throw them away.

| Phase | Weeks (indicative) | Outcome | Builds on |
| --- | --- | --- | --- |
| **0. Foundation finish** | 1-4 | OIDC/BFF sign-in, PostgreSQL run, worker process, deploy to one environment (ADR-004 accepted; ADR-005 for our own environment) | MVP-0 remainder |
| **1. Pilot-ready Copilot** | 5-14 | Alert intake adapter, cases module, triage model v1 (interpretable ML with reason codes, trained on synthetic labels), entity 360, closure-note + SAR drafting, outcome dashboard, audit pack | MVP-1 (re-scoped) + FR-TRI-* + FR-OUT-01 |
| **2a. Internal pilot** | 15-18 | UST analysts as a mock compliance team on a large synthetic Indian dataset (thousands of labelled alerts, UPI and cash typologies); A/B against manual work; first ROI note and model validation pack | Pilot playbook (section 7) |
| **2b. External design partner** | 19-26 | One Indian bank/NBFC, in their VPC, on masked historical alerts | Results of 2a |
| **3. Network Intelligence** | 19-28 (parallel) | Account/counterparty graph, UPI mule-ring and pass-through detection, network view in the case | FR-NET-01 |
| **4. Screening+, KYC Lifecycle, governance** | 28+ | Explainable discounting, event-driven KYC, model/prompt registry, goAML export, tenant isolation | MVP-2, MVP-3 |

Phase 1 also needs a **synthetic data generator**: today's 50-row CSV cannot train or evaluate a triage model.

---

## 7. Pilot design (how we prove value)

- **Internal pilot (2a):** UST analysts and one person acting as officer, on synthetic data only. It proves the workflow, usability and grounding; it cannot prove ROI or triage accuracy, because the model learns the generator's own patterns. Report it that way.
- **Partner (2b):** one institution, one line of business, 2-3 analysts and one officer.
- **Data:** the partner's masked historical alerts inside their environment. No real data leaves their environment.
- **Method:** A/B by case. Half worked the usual way, half with the copilot; same QA checklist.
- **Success targets (to agree with the partner, illustrative):**
  - 40%+ reduction in median time-to-close for alerts
  - Top-20% triage band contains most SAR-worthy alerts
  - 0 fabricated facts in drafts (grounding gate)
  - QA pass rate equal or better than baseline
  - Officer edit distance falling across the pilot
- **Exit artefacts:** ROI note, model validation pack (SR 11-7 style), DPIA, security review, case study.

---

## 8. Risks specific to the product (beyond ROADMAP.md section 6)

| Risk | Mitigation |
| --- | --- |
| Triage score seen as "AI deciding" | Score only orders the queue; never auto-closes; reason codes shown; Model Risk validation before use |
| Incumbent tool export is hard | Generic alert schema + file drop; services team builds mappings |
| Model cost per alert too high at volume | Use the LLM only for drafting; triage uses a small local model; cache entity briefs; token budgets |
| Regulators differ by country | India first (RBI/FIU-IND), then one more jurisdiction; rules and retention as configuration |
| Data residency | On-prem / VPC deployment; per-customer model hosting (decision 8) lets the self-hosted model be primary |
| Phase 1 is too large for 10 weeks | Ingestion, detection and cases are empty modules today; Phase 1 adds intake, triage ML, closure notes and metrics. Re-baseline after Phase 0; cut SAR-flow polish before cutting metrics |
| Synthetic-only results oversold | Internal pilot reports workflow and grounding results only; ROI claims wait for the partner pilot |
| Demo-only identity and data reach a client by mistake | Phase 0 gate: no client demo on the production stack until OIDC and PostgreSQL are live |

---

## 9. Decisions to discuss before implementation

1. **Positioning:** ~~overlay copilot (recommended) or full monitoring platform?~~ **Decided 2026-12-17: overlay copilot with alert triage.** Our own rules stay as the optional Starter Rules pack.
2. **First market:** **Decided 2026-12-17: mid-size Indian banks and NBFCs.**
3. **Wedge feature:** **Decided 2026-12-17: alert triage + closure-note drafting.** SAR drafting stays in the product but is not the headline.
4. **Triage model:** **Decided 2026-12-17: interpretable ML with reason codes** (local, no LLM; never auto-closes).
5. **Deployment default:** **Decided 2026-12-17: customer VPC / on-prem.**
6. **Expansion order:** **Decided 2026-12-17: Network Intelligence (mule detection) first**, then Screening+ and KYC Lifecycle (both largely built).
7. **Pilot:** **Decided 2026-12-17: internal pilot first** inside UST on synthetic data with a mock compliance team; approach an external design partner afterwards with the results. Still open: owners for ADR-005 platform, identity provider and sanctions list licence.
8. **LLM hosting:** **Decided 2026-12-17: per-customer choice.** Claude through an approved route stays the default; a configuration switch makes the self-hosted model primary for customers that forbid external calls. All calls still go through the router and guardrails. Needs a CLAUDE.md and ADR update (not done yet).

### 9.1 What the decisions imply (to confirm)

| Area | Implication |
| --- | --- |
| Regulatory content | Indian typologies first: cash structuring under the ₹10 lakh CTR threshold, UPI mule fan-in/fan-out, round-tripping. The grounding gate currently whitelists the US $10,000 CTR figure; it needs INR thresholds per jurisdiction config. Amounts in INR with lakh/crore formatting. |
| Reporting | FIU-IND **goAML** export (STR/CTR) moves ahead of FinCEN BSA XML. Still file-only; a human submits. |
| Privacy | DPDP Act 2023 consent, purpose limitation and erasure; existing no-ID-number rule stays. |
| Model hosting | Indian banks often require data to stay in India. Claude must be reached through an in-country or contractually approved route, or the self-hosted model becomes primary for that customer. Decided as per-customer choice (decision 8); the CLAUDE.md router policy (Claude primary) needs a documented exception. |
| Triage ML | Needs labelled past dispositions. Phase 1 trains on synthetic labelled alerts; the pilot retrains on the partner's masked history inside their environment. Model-risk validation pack (reason codes, stability, bias checks) is a pilot exit artefact. |
| Deployment | ADR-005 narrows to a portable package: Kubernetes + Helm (plus a docker-compose variant for small NBFCs), PostgreSQL, Redis, optional air-gapped mode with local models. Our own hosted staging is only for demos and CI. |
| Wedge | New work in Phase 1: alert intake adapter, cases module, triage model, closure-note template and grounding, outcome metrics. |

Next steps, in order:
1. **Done 2026-12-18:** updated `PRD_v2.md` (FR-TRI, FR-OUT, FR-SCR-06, FR-NET-01 rows; re-scoped MVP-1; India and goAML first), `ROADMAP.md` (phases above), ADR-005 (portable on-prem package), a new ADR for per-customer model hosting, and the router rule in `CLAUDE.md`.
2. Phase 0: OIDC/BFF sign-in, PostgreSQL run, worker process.
3. Phase 1: synthetic Indian data generator, alert intake adapter, cases module, triage model, closure notes, outcome metrics.
