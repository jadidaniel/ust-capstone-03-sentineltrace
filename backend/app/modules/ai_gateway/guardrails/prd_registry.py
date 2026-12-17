# ruff: noqa: ANN001, ANN202, E501  (prototype style; see README)
"""The 24 guardrail controls from docs/PRD.md, numbered P01-P24, and the order they run in.

This is the only control registry. Each PRD row maps to one ``Control`` whose ``checks``
are the functions that enforce it per request. A control with no per-request check
names where it is enforced in ``enforced_by`` (startup, deployment, or a helper that the
SAR pipeline calls). Those entries are a handoff record, not runtime behaviour.

The layer modules import ``app.modules.ai_gateway.guardrails.middleware``, so middleware imports this
module lazily (inside a function), never at load time.

Not wired per request, on purpose (see docs/PROGRESS.md "Status"):
  * P01: the API enforces the bearer token itself (app/api.py ``current_user``).
    ``l1_gateway.make_p01_check`` is a second copy and stays unwired.
  * P09: the account check is unwired because its assignment table is empty by default,
    so wiring it would deny every account. Only the document ACL and tenant checks run.
v1.1: officer narrative edits pass ``review_text.check_review_text`` (P02, P05, P18, P19, P22),
which blocks and never masks.
Wired outside the per-request pipeline: P02 breaker in llm_router, P03 ZDR header on Claude calls;
P03 endpoint and P15 MCP checks via ``startup.run_startup_checks`` (the API must call it).
"""

from __future__ import annotations

from app.modules.ai_gateway.guardrails import l2_input, l4_tool, l6_output
from app.modules.ai_gateway.guardrails import middleware as m
from app.modules.ai_gateway.guardrails.middleware import Control


def _check(module, number: int):
    """Return the check function a layer module registers under ``number``."""
    for num, _name, _phase, fn in module.CHECKS:
        if num == number:
            return fn
    raise KeyError(f"{module.__name__} has no check P{number:02d}")


PRD_CONTROLS: tuple[Control, ...] = (
    # L1 Gateway
    Control(
        "P01",
        1,
        "OIDC bearer and virtual keys",
        "request",
        (),
        enforced_by="app/api.py current_user: HS256 bearer check, 401 on failure",
    ),
    Control(
        "P02",
        1,
        "rate limit, token budget, request size, tool-call cap, circuit breaker",
        "request",
        (m.c01_request_size, m.c02_rate_limit, m.c03_token_budget, m.c19_execution_limits),
        enforced_by="API route length limit; officer edits over 8,000 characters refused by review_text.check_review_text; breaker: l1_gateway.call_with_fallback, called by llm_router.LLMRouter.chat (tests/test_startup_and_breaker.py)",
    ),
    Control(
        "P03",
        1,
        "private endpoints, ZDR header, model allowlist",
        "request",
        (m.c04_model_allowlist,),
        enforced_by="startup: guardrails.startup.run_startup_checks -> l1_gateway.assert_private_endpoints (caller must invoke); ZDR: zdr_headers sent by llm_router",
    ),
    # L2 Input
    Control(
        "P04",
        2,
        "PII and secret redaction",
        "request",
        (m.c05_pii_email_phone, m.c06_pii_card_gov_id),
    ),
    Control(
        "P05",
        2,
        "injection and jailbreak classifier",
        "request",
        (m.c07_injection_block, m.c08_structural_spoof_block, _check(l2_input, 5)),
    ),
    Control("P06", 2, "topic rail", "request", (_check(l2_input, 6),)),
    Control(
        "P07",
        2,
        "harmful-content moderation",
        "request",
        (m.c09_topic_rail, _check(l2_input, 7)),
    ),
    Control(
        "P08",
        2,
        "business-domain rule pack (RBI FREE-AI, PCI-DSS)",
        "request",
        (),
        enforced_by="policies/rbi_pci_rule_pack.json, linted by tests/test_guardrails_l2.py",
    ),
    # L3 RAG and memory
    Control(
        "P09",
        3,
        "permission-aware retrieval (ReBAC)",
        "request",
        (m.c10_document_acl, m.c11_tenant_isolation),
        enforced_by="account assignment is enforced in app/api.py; l3_rag.p09 stays unwired per request (assignment table empty by default)",
    ),
    Control(
        "P10",
        3,
        "document sanitizer and spotlighting",
        "request",
        (m.c12_spotlight,),
        enforced_by="policy ingestion sanitiser: l3_rag (P10 helper, run at ingest)",
    ),
    Control(
        "P11",
        3,
        "memory-write validation and erasure",
        "request",
        (),
        enforced_by="l3_rag memory-write helpers; erase routes in app/api.py",
    ),
    # L4 Tool
    Control(
        "P12",
        4,
        "OBO user-scoped token per tool call",
        "request",
        (m.c13_obo_present, m.c14_obo_expiry_audience, _check(l4_tool, 12)),
    ),
    Control(
        "P13",
        4,
        "policy-as-code (role x action x resource)",
        "request",
        (m.c15_opa_policy, m.c17_tool_allowlist, _check(l4_tool, 13)),
    ),
    Control(
        "P14",
        4,
        "human-in-the-loop (requires_compliance_hitl)",
        "request",
        (m.c16_hitl_flag,),
        enforced_by="SARAssistant._review_gate (listed officer, four-eyes) and the 403 on the file route",
    ),
    Control(
        "P15",
        4,
        "MCP pinning and tool-description scan",
        "request",
        (),
        enforced_by="startup: guardrails.startup.run_startup_checks -> l4_tool.assert_mcp_startup + mcp_pins.py (caller must invoke; hashes not yet pinned, reported as unpinned)",
    ),
    # L5 Sandbox
    Control(
        "P16",
        5,
        "container isolation (non-root)",
        "request",
        (),
        enforced_by="tests/test_deploy_config.py (Dockerfile, compose)",
    ),
    Control(
        "P17",
        5,
        "egress allowlist",
        "request",
        (m.c18_egress_allowlist,),
        enforced_by="tests/test_deploy_config.py (compose and squid policy)",
    ),
    # L6 Output
    Control(
        "P18",
        6,
        "output DLP block, then masking",
        "response",
        (_check(l6_output, 18), m.c20_output_dlp),
        enforced_by="officer edits pass review_text.check_review_text: blocked, never masked",
    ),
    Control(
        "P19",
        6,
        "markdown and link exfiltration filter",
        "response",
        (_check(l6_output, 19),),
        enforced_by="officer edits with external links are refused by review_text.check_review_text",
    ),
    Control("P20", 6, "groundedness", "response", (m.c21_groundedness,)),
    Control("P21", 6, "canary detection", "response", (m.c22_canary,)),
    Control(
        "P22",
        6,
        "schema and encoding validation",
        "response",
        (),
        enforced_by="l6_output.validate_or_reask (called by the SAR pipeline on the parsed payload); raw HTML refused in officer edits and the UI renders plain text",
    ),
    Control("P23", 6, "AI labelling", "response", (m.c23_ai_label,)),
    Control("P24", 6, "OTel audit, SIEM, go-live gates", "response", (m.c24_audit,)),
)

# Run order: request controls by PRD number, then response controls by PRD number.
# P18 (output DLP block) runs before the masking step inside the same control, so a seeded
# PAN is blocked rather than silently masked.
PRD_REQUEST_CONTROLS: tuple[Control, ...] = tuple(c for c in PRD_CONTROLS if c.phase == "request")
PRD_RESPONSE_CONTROLS: tuple[Control, ...] = tuple(c for c in PRD_CONTROLS if c.phase == "response")
