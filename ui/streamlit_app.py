"""SentinelTrace investigator review screen (Streamlit).

Talks only to the backend API (contract/schemas.py); it never imports backend
code or calls a model. During development, point it at the mock:

    uvicorn ui.mock_api:app --port 8001
    streamlit run ui/streamlit_app.py          # API_URL defaults to http://127.0.0.1:8001

Safety rules for this file:
  - Model-written text is shown only in text areas or tables, never rendered as markdown or
    HTML, so links, images and scripts in a narrative do nothing (guardrail 19).
  - The only HTML rendered comes from ui/theme.py, which escapes every string it prints.
  - Any server string placed in a markdown message goes through md_escape().
"""

from __future__ import annotations

import hashlib
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from contract.schemas import CaseDetail, SARDraft, SARSections  # noqa: E402
from ui import theme  # noqa: E402
from ui.api_client import MOCK_USERS, ApiClient, ApiError  # noqa: E402

SEVERITY_ICON = {"high": "🔴", "medium": "🟠", "low": "🟡"}
SECTION_NAMES = ("who", "what", "when", "where", "why")
_MD_SPECIAL = re.compile(r"([\\`*_{}\[\]()#+\-.!|<>~:])")


def md_escape(text: str) -> str:
    """Escape markdown so server text is shown literally."""
    return _MD_SPECIAL.sub(r"\\\1", text)


def flash(message: str, kind: str = "success") -> None:
    st.session_state["flash"] = (kind, message)


def show_flash() -> None:
    if "flash" in st.session_state:
        kind, message = st.session_state.pop("flash")
        getattr(st, kind)(message)


def call(fn, *args, ok: str | None = None, **kwargs):
    """Run an API call; on success optionally flash `ok` and rerun, on failure show the error."""
    try:
        result = fn(*args, **kwargs)
    except ApiError as exc:
        st.error(f"Request refused ({exc.status}): {md_escape(exc.detail)}")
        return None
    if ok:
        flash(ok)
        st.rerun()
    return result


# --------------------------------------------------------------------------- page
st.set_page_config(page_title="SentinelTrace · AML Review", page_icon="🛡️", layout="wide")
theme.inject()

with st.sidebar:
    theme.brand()
    st.subheader("Sign in")
    user_label = st.selectbox("User", list(MOCK_USERS), key="user", help="Mock OIDC login for development.")
    token, role = MOCK_USERS[user_label]
    is_officer = role == "compliance_officer"
    api = ApiClient(token)

    try:
        h = api.health()
        theme.show_pills(
            theme.pill("Claude", "ok" if h.claude_available else "danger", "●"),
            theme.pill("Ollama", "ok" if h.ollama_available else "danger", "●"),
        )
    except ApiError as exc:
        st.error(f"Backend unreachable: {md_escape(exc.detail)}")
        st.stop()

    cases = call(api.cases)
    if cases is None:
        st.stop()
    st.subheader("Cases")
    if not cases:
        st.info("No flagged cases assigned to you.")
        st.stop()
    by_id = {c.case_id: c for c in cases}
    case_id = st.radio(
        "Flagged accounts",
        list(by_id),
        format_func=lambda cid: (
            f"{SEVERITY_ICON[by_id[cid].max_severity]} {by_id[cid].account_id} · "
            f"{', '.join(theme.nice(t) for t in by_id[cid].typologies)}"
        ),
        key=f"case-{token}",
        label_visibility="collapsed",
    )

    simulate_outage = False
    if h.simulated:  # only the mock API can fake an outage; the real one ignores the flag
        st.subheader("Demo controls")
        simulate_outage = st.toggle(
            "Simulate Claude outage",
            key="outage",
            help="Mock API only: the draft is labelled as coming from the Ollama fallback.",
        )

case: CaseDetail | None = call(api.case, case_id)
if case is None:
    st.stop()

draft_status = case.draft.status if case.draft else None
st.title(case.account_id)
theme.show_pills(
    theme.pill(theme.ROLE_LABEL[role], "info", "👤"),
    theme.pill(f"SAR: {theme.STATUS_LABEL[draft_status]}", theme.STATUS_TONE[draft_status]),
    theme.pill("Synthetic data only", "neutral"),
    theme.pill("Officer approval required for every SAR", "neutral", "🔒"),
)
show_flash()

flagged_ids = {tid for f in case.findings for tid in f.txn_ids}
flagged_amount = sum(t.amount_usd for t in case.transactions if t.txn_id in flagged_ids)
m1, m2, m3, m4 = st.columns(4)
m1.metric("Flagged transactions", len(flagged_ids))
m2.metric("Flagged amount", f"${flagged_amount:,.2f}")
m3.metric("Typologies", len({f.typology for f in case.findings}))
m4.metric("Sanctions / PEP hits", len(case.sanctions_hits))

# A radio keeps the chosen view across reruns (st.tabs jumps back to the first tab).
view = st.radio(
    "View", ["Evidence", "SAR draft", "Audit trail"], horizontal=True, key="view", label_visibility="collapsed"
)

# --------------------------------------------------------------------------- evidence
if view == "Evidence":
    st.subheader("Findings")
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "Severity": f"{SEVERITY_ICON[f.severity]} {f.severity.capitalize()}",
                    "Typology": theme.nice(f.typology),
                    "Transactions": ", ".join(f.txn_ids),
                    "What was found": f.summary,
                }
                for f in case.findings
            ]
        ),
        hide_index=True,
        width="stretch",
        column_config={"What was found": st.column_config.TextColumn(width="large")},
    )

    st.subheader("Sanctions and PEP screening")
    if case.sanctions_hits:
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Transaction": s.txn_id,
                        "Counterparty": s.counterparty,
                        "Matched entity": s.matched_entity,
                        "List": s.list_type,
                        "Match score": s.score,
                        "Threshold": s.threshold,
                    }
                    for s in case.sanctions_hits
                ]
            ),
            hide_index=True,
            width="stretch",
            column_config={
                "Match score": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%.0f%%"),
                "Threshold": st.column_config.NumberColumn(format="%.0f%%"),
            },
        )
    else:
        st.success("No counterparty matched the sanctions or PEP list.")

    st.subheader("Transactions")
    st.caption("Card numbers and other identifiers are masked before they reach this screen.")
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "Flagged": t.txn_id in flagged_ids,
                    "Txn ID": t.txn_id,
                    "Date": t.date,
                    "Counterparty": t.counterparty,
                    "Type": theme.nice(t.txn_type.lower()),
                    "Amount": t.amount_usd,
                    "Channel": t.channel.capitalize() if len(t.channel) > 3 else t.channel,
                    "Memo": t.memo,
                }
                for t in case.transactions
            ]
        ),
        hide_index=True,
        width="stretch",
        column_config={
            "Flagged": st.column_config.CheckboxColumn(width="small"),
            "Amount": st.column_config.NumberColumn(format="dollar"),
        },
    )


# --------------------------------------------------------------------------- SAR draft
def draft_badges(d: SARDraft) -> None:
    if d.provider == "claude":
        provider = theme.pill(f"Provider: Claude ({d.model})", "ok", "✓")
    else:
        provider = theme.pill("Fallback model in use", "warn", "⚠")
    pills = [theme.pill("AI-generated", "info", "🤖"), provider]
    if d.grounded:
        pills.append(theme.pill("Grounded: IDs and amounts match the ledger", "ok", "✓"))
    theme.show_pills(*pills)
    st.caption(md_escape(d.ai_label))
    if d.provider != "claude":
        st.warning(
            f"Fallback: Ollama ({md_escape(d.model)}) answered because Claude was unavailable. "
            f"Reason: {md_escape(d.fallback_reason or 'not given')}"
        )
    if not d.grounded:
        st.error("Not grounded. Approval is blocked until the narrative is fixed or rejected.")
        for issue in d.grounding_issues:
            st.text(f"• {issue}")


def sections_editor(d: SARDraft, editable: bool) -> SARSections:
    values = {}
    left, right = st.columns(2, gap="large")
    placement = {"who": left, "what": left, "when": left, "where": right, "why": right}
    heights = {"who": 68, "what": 130, "when": 68, "where": 68, "why": 190}
    for name in SECTION_NAMES:
        saved = getattr(d.sections, name)
        with placement[name]:
            # The key includes the saved text, so the box refreshes when the server copy changes.
            values[name] = st.text_area(
                name.capitalize(),
                value=saved,
                key=f"{d.draft_id}-{name}-{hashlib.sha1(saved.encode()).hexdigest()[:8]}",
                disabled=not editable,
                height=heights[name],
            )
    return SARSections(**values) if all(v.strip() for v in values.values()) else d.sections


if view == "SAR draft":
    d = case.draft
    if d is None or d.status == "rejected":
        if d is not None:
            st.info(f"The previous draft was rejected by {md_escape(d.decided_by or 'an officer')}.")
        else:
            st.info("No SAR draft yet. Run the investigation to analyse the transactions, screen the parties and draft a narrative.")
        if st.button("Run investigation", type="primary"):
            with st.spinner("Running TxnAnalyzer → SanctionsScreen → SARDrafter..."):
                call(api.investigate, case.case_id, simulate_outage, ok="Draft created.")
    else:
        draft_badges(d)
        st.caption(
            f"Draft {d.draft_id} · {theme.STATUS_LABEL[d.status].lower()} · drafted by {d.drafted_by}"
            + (f" · decided by {d.decided_by}" if d.decided_by else "")
            + (" · edited by officer" if d.edited_by_officer else "")
        )

        pending = d.status == "pending_officer_approval"
        edited = sections_editor(d, editable=is_officer and pending)
        st.caption("Cited transactions: " + (", ".join(d.cited_txn_ids) or "none"))

        if pending and not is_officer:
            st.info("Waiting for a Compliance Officer to approve, edit or reject this draft.")
        elif pending:
            comment = st.text_input("Comment for the audit trail (optional)", key=f"{d.draft_id}-comment")
            c1, c2, c3 = st.columns(3)
            if c1.button("Approve", type="primary", disabled=not d.grounded, width="stretch"):
                call(api.decide, case.case_id, "approve", comment=comment, ok="SAR approved.")
            if c2.button("Save edits & approve", width="stretch"):
                call(api.decide, case.case_id, "edit", sections=edited, comment=comment, ok="Edits saved and SAR approved.")
            if c3.button("Reject", width="stretch"):
                call(api.decide, case.case_id, "reject", comment=comment, ok="SAR rejected.")
        elif d.status == "approved":
            if is_officer:
                if st.button("File SAR", type="primary"):
                    receipt = call(api.file, case.case_id)
                    if receipt:
                        st.session_state[f"receipt-{case.case_id}"] = receipt
                        flash("SAR marked as filed. Nothing is sent to any regulator.")
                        st.rerun()
            else:
                st.info("Approved. Waiting for the Compliance Officer to file it.")
        elif d.status == "filed":
            st.success(f"Filed by {md_escape(d.decided_by or 'officer')}.")
            receipt = st.session_state.get(f"receipt-{case.case_id}")
            if receipt:
                st.text_area("Export", receipt.export_text, height=220, disabled=True)
                st.download_button("Download SAR", receipt.export_text, file_name=f"sar_{receipt.draft_id}.txt")

# --------------------------------------------------------------------------- audit
if view == "Audit trail":
    events = call(api.audit, case.case_id) or []
    hide_views = st.checkbox("Hide page views", value=True)
    rows = [
        {
            "When": e.ts,
            "Who": e.actor,
            "Role": theme.ROLE_LABEL.get(e.role, e.role),
            "Action": theme.ACTION_LABEL.get(e.action, theme.nice(e.action)),
            "Details": e.detail,
        }
        for e in events
        if not (hide_views and e.action == "view_case")
    ]
    if rows:
        st.dataframe(
            pd.DataFrame(rows),
            hide_index=True,
            width="stretch",
            column_config={"When": st.column_config.DatetimeColumn(format="D MMM YYYY, HH:mm:ss")},
        )
    else:
        st.info("No actions recorded yet.")
