"""Command line entry for /investigate-txn: draft a SAR brief for one account.

    python -m app.cli investigate ACC-9042 [--analyst ID] [--case-id ID] [--json]

The brief is always a DRAFT held for a Compliance Officer (requires_compliance_hitl = True);
this CLI cannot approve or file anything.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from typing import Any, TextIO

from app.agents import InvestigationPipeline, PipelineResult
from app.llm_router import LLMRouter, LLMRouterError
from app.sar_assistant import SARError
from app.sar_schema import SECTIONS

ACCOUNT_RE = re.compile(r"^ACC-[A-Z0-9-]{1,32}$")
BANNER = "SAR BRIEF - AI-GENERATED DRAFT - REQUIRES COMPLIANCE OFFICER APPROVAL (requires_compliance_hitl = True)"


def render_brief(result: PipelineResult) -> str:
    payload = result.payload()
    lines = [BANNER, "=" * len(BANNER)]
    lines += [
        f"Case: {payload['case_id']}   Account: {payload['account_id']}   Draft: {payload['draft_id']}",
        f"Provider: {payload['provider']}   Status: {payload['status']}   Time: {result.elapsed_s:.1f}s",
        "",
        "Typology findings",
    ]
    lines += [f"  - {f['typology']} ({f['severity']}): {', '.join(f['txn_ids'])}" for f in payload["findings"]] or ["  none"]
    lines += ["", "Sanctions / PEP screening"]
    lines += [
        f"  - {h['txn_id']}: {h['match_type']} match to '{h['entity_name']}' (score {h['score']:.2f})"
        for h in payload["screening_hits"]
    ] or ["  no hits"]
    lines += ["", "Narrative (5Ws)"]
    lines += [f"  {name.capitalize()}: {payload['narrative'][name]}" for name in SECTIONS]
    lines += ["", f"Cited transactions: {', '.join(payload['cited_txn_ids'])}", f"Labels: {' | '.join(payload['labels'])}"]
    return "\n".join(lines)


def main(
    argv: list[str] | None = None,
    *,
    router: Any | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    out, err = out or sys.stdout, err or sys.stderr
    parser = argparse.ArgumentParser(prog="app.cli", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    inv = sub.add_parser("investigate", help="draft a SAR brief for an account")
    inv.add_argument("account")
    inv.add_argument("--analyst", default=os.getenv("SENTINEL_ACTOR", "analyst-cli"))
    inv.add_argument("--case-id", default=None)
    inv.add_argument("--json", action="store_true", help="print the schema-valid SAR payload")
    args = parser.parse_args(argv)

    if not ACCOUNT_RE.match(args.account):
        print("error: account must look like ACC-1234", file=err)
        return 2
    try:
        pipeline = InvestigationPipeline(router=router or LLMRouter())
        result = pipeline.run(args.account, args.analyst, args.case_id)
    except (SARError, LLMRouterError) as exc:
        print(f"error: {exc}", file=err)
        return 1
    print(json.dumps(result.payload(), indent=2) if args.json else render_brief(result), file=out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
