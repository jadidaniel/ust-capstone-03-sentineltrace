"""PRD guardrail controls (docs/PRD.md numbering, P-ids) wired into the pipeline.

The layer modules import ``app.guardrails.middleware``, so middleware must import this
module lazily (inside a function), never at load time.

Not wired per request, on purpose:
  * P01 (OIDC bearer): its default check fails closed until the gateway passes the bearer
    token in. Wiring it now would reject every request. See l1_gateway.make_p01_check.
  * P02, P03 (breaker, endpoint privacy): llm_router and startup concerns.
  * P10, P11 (policy sanitiser, memory writes): ingestion and persistence helpers.
  * P15 (MCP startup scan): called once at application startup.
  * P16, P17 (container and egress): deployment configuration, checked by tests.
  * P22, P23 (schema re-ask, AI label): applied by the SAR pipeline to the parsed payload.
"""

from __future__ import annotations

from app.guardrails import l2_input, l4_tool, l6_output
from app.guardrails.middleware import Control

_LAYER_OF = {5: 2, 6: 2, 7: 2, 12: 4, 13: 4, 18: 6, 19: 6}
# l3_rag (P09) is not listed: its account-assignment table is empty by default, so wiring
# it would deny every account. Enable it when the assignment source (data file or IdP
# group mapping) exists and configure_assignments() runs at startup.
_MODULES = (l2_input, l4_tool, l6_output)


def _controls_from(module) -> tuple[Control, ...]:
    return tuple(
        Control(cid=f"P{number:02d}", layer=_LAYER_OF[number], name=name, phase=phase, check=check)
        for number, name, phase, check in module.CHECKS
    )


_ALL = tuple(c for m in _MODULES for c in _controls_from(m))

# Request order: P05 injection, P07 harmful content, P06 topic rail, P09 account access,
# P12 per-tool OBO scope, P13 tool policy. Response order: P18 DLP, P19 link filter.
PRD_REQUEST_CONTROLS: tuple[Control, ...] = tuple(c for c in _ALL if c.phase == "request")
PRD_RESPONSE_CONTROLS: tuple[Control, ...] = tuple(c for c in _ALL if c.phase == "response")
