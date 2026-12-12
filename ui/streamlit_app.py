"""SentinelTrace investigator review screen (Streamlit).

Talks only to the backend API (contract/schemas.py); it never imports backend
code or calls a model. During development, point it at the mock:

    uvicorn ui.mock_api:app --port 8001
    streamlit run ui/streamlit_app.py          # API_URL defaults to http://localhost:8001

Safety rules for this file:
  - Model-written text is shown only in text areas or tables, never through st.markdown,
    so links, images and HTML in a narrative are not rendered (guardrail 19).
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
from ui.api_client import MOCK_USERS, ApiClient, ApiError  # noqa: E402

SEVERITY_ICON = {"high": "🔴", "medium": "🟠", "low": "🟡"}
STATUS_TEXT = {
    None: "no draft",
    "pending_officer_approval": "awaiting officer",
    "approved": "approved",
    "rejected": "rejected",
    "filed": "filed",
}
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

with st.sidebar:
    st.header("Sign in")
    st.caption("Mock OIDC login for development.")
    user_label = st.selectbox("User", list(MOCK_USERS), key="user")
    token, role = MOCK_USERS[user_label]
    is_officer = role == "compliance_officer"
    api = ApiClient(token)

    try:
        h = api.health()
        st.caption(
            f"Claude: {'🟢 up' if h.claude_available else '🔴 down'} · "
            f"Ollama: {'🟢 up' if h.ollama_available else '🔴 down'}"
        )
    except ApiError as exc:
        st.error(f"Backend unreachable: {md_escape(exc.detail)}")
        st.stop()

    cases = call(api.cases)
    if cases is None:
        st.stop()
    st.header("Cases")
    if not cases:
        st.info("No flagged cases assigned to you.")
        st.stop()
    by_id = {c.case_id: c for c in cases}
    case_id = st.radio(
        "Flagged accounts",
        list(by_id),
        format_func=lambda cid: (
            f"{SEVERITY_ICON[by_id[cid].max_severity]} {by_id[cid].account_id} · "
            f"{', '.join(by_id[cid].typologies)}"
        ),
        key=f"case-{token}",
    )

    st.divider()
    st.subheader("Demo controls")
    simulate_outage = st.toggle(
        "Simulate Claude outage",
        key="outage",
        help="Mock API only: the draft is labelled as coming from the Ollama fallback.",
    )

case: CaseDetail | None = call(api.case, case_id)
if case is None:
    st.stop()

st.title(f"{case.account_id}")
st.caption(
    f"{'Compliance Officer' if is_officer else 'Investigator'} view · "
    f"SAR: {STATUS_TEXT[case.draft.status if case.draft else None]} · "
    "Synthetic data only · Every SAR needs Compliance Officer approval"
)
show_flash()

# A radio keeps the chosen view across reruns (st.tabs jumps back to the first tab).
view = st.radio("View", ["Evidence", "SAR draft", "Audit trail"], horizontal=True, key="view", label_visibility="collapsed")

# --------------------------------------------------------------------------- evidence
if view == "Evidence":
    st.subheader("Findings")
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "severity": f"{SEVERITY_ICON[f.severity]} {f.severity}",
                    "typology": f.typology,
                    "txn_ids": ", ".join(f.txn_ids),
                    "summary": f.summary,
                }
                for f in case.findings
            ]
        ),
        hide_index=True,
        width="stretch",
    )

    st.subheader("Sanctions and PEP screening")
    if case.sanctions_hits:
        st.dataframe(
            pd.DataFrame([h.model_dump() for h in case.sanctions_hits]),
            hide_index=True,
            width="stretch",
            column_config={"score": st.column_config.ProgressColumn("score", min_value=0, max_value=100)},
        )
    else:
        st.info("No counterparty matched the sanctions or PEP list.")

    st.subheader("Transactions (masked)")
    flagged = {tid for f in case.findings for tid in f.txn_ids}
    st.dataframe(
        pd.DataFrame([{"flagged": t.txn_id in flagged, **t.model_dump()} for t in case.transactions]),
        hide_index=True,
        width="stretch",
    )


# --------------------------------------------------------------------------- SAR draft
def draft_badges(d: SARDraft) -> None:
    st.info(f"🤖 {md_escape(d.ai_label)}")
    if d.provider == "claude":
        st.success(f"Provider: Claude ({md_escape(d.model)})")
    else:
        st.warning(
            f"Fallback: Ollama ({md_escape(d.model)}) answered because Claude was unavailable. "
            f"Reason: {md_escape(d.fallback_reason or 'not given')}"
        )
    if d.grounded:
        st.success("Grounded: every cited transaction ID and amount matches the ledger.")
    else:
        st.error("Not grounded. Approval is blocked until the narrative is fixed or rejected.")
        for issue in d.grounding_issues:
            st.text(f"• {issue}")


def sections_editor(d: SARDraft, editable: bool) -> SARSections:
    values = {}
    for name in SECTION_NAMES:
        saved = getattr(d.sections, name)
        # The key includes the saved text, so the box refreshes when the server copy changes.
        values[name] = st.text_area(
            name.capitalize(),
            value=saved,
            key=f"{d.draft_id}-{name}-{hashlib.sha1(saved.encode()).hexdigest()[:8]}",
            disabled=not editable,
            height=90,
        )
    return SARSections(**values) if all(v.strip() for v in values.values()) else d.sections


if view == "SAR draft":
    d = case.draft
    if d is None or d.status == "rejected":
        if d is not None:
            st.info(f"The previous draft was rejected by {md_escape(d.decided_by or 'an officer')}.")
        if st.button("Run investigation", type="primary"):
            with st.spinner("Running TxnAnalyzer → SanctionsScreen → SARDrafter..."):
                call(api.investigate, case.case_id, simulate_outage, ok="Draft created.")
    else:
        draft_badges(d)
        st.caption(
            f"Draft {d.draft_id} · status: {STATUS_TEXT[d.status]} · drafted by {d.drafted_by}"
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
    rows = [e.model_dump() for e in events if not (hide_views and e.action == "view_case")]
    if rows:
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    else:
        st.info("No actions recorded yet.")
