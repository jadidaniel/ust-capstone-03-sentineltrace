# ADR-008: Model hosting chosen per customer

Status: Proposed · Date: 2026-12-18 · Requirements: `PRD_v2.md` FR-AI-01, NFR-15 · Source: `PRODUCT_PLAN.md` decision 8

## Context
The capstone rule is fixed: Claude is the primary model and a self-hosted model (Ollama) is the fallback when Claude fails. The first market is mid-size Indian banks and NBFCs, installed in their own environment (ADR-005). Many such institutions require data to stay in India or allow no outbound call to an external model provider. A single fixed policy would either exclude those customers or force everyone onto a weaker model.

## Decision
- The model route is a **deployment setting**, `MODEL_PRIMARY = claude | self_hosted`, fixed at install time and changed only by an Admin with four-eyes and an audit event.
- **Default `claude`:** Claude through a route the customer has approved (direct API, or a cloud provider's hosted Claude in an approved region), with the self-hosted model as the fallback, as today.
- **`self_hosted`:** the in-cluster model is primary and there is **no external model route at all**; the egress allowlist has no model host. A second self-hosted replica or model can act as the fallback.
- **Unchanged in both modes:** every call goes through the AI gateway (production) or `app/llm_router.py` (prototype); guardrails P01 to P24 run on input and output; masking happens before the prompt; the grounding gate, HITL flag, AI label and audit are identical. The result records the provider, model ID and mode.
- Each install records the mode, the approved route and the evaluation result on the golden sets in its release record.

## Consequences
- Customers that forbid external calls can still buy the product.
- Draft quality in `self_hosted` mode may be lower; the grounding gate still rejects fabricated facts, and the golden-set evaluation must pass before such an install goes live.
- Self-hosted-primary installs need GPU capacity sized for the drafting load (open: platform lead).
- Two modes double part of the test matrix: CI runs the gateway tests in both modes, plus an egress test for `self_hosted`.
- The project rule in `CLAUDE.md` section 2 is updated to name the default and this exception.

## Alternatives considered
- **Claude only, self-hosted only on failure (today's rule):** simplest, but excludes institutions that allow no external model calls.
- **Self-hosted primary everywhere:** maximum data control, but weaker drafts and GPU cost for every customer.
- **Per-request choice:** too easy to misconfigure and hard to audit; rejected in favour of a per-install setting.

## Open items
- Which Claude routes are approved for Indian customers, and their data-retention terms (procurement and legal).
- The self-hosted model for production (the prototype uses `llama3.1:8b` on CPU, about 100 to 120 s per SAR, which is too slow as a primary).
- GPU sizing per install.
