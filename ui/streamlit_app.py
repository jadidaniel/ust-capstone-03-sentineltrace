"""AML/KYC Investigation Assistant (Streamlit review screen, FR-08).

Run from the repo root (API first):
    uvicorn app.api:create_app --factory --port 8000
    streamlit run ui/streamlit_app.py

The UI is a client of the FastAPI service (ui/api_client.py). It never calls a model, the
pipeline, or the ledger directly. All text is shown as plain text (no unsafe HTML), so model
output cannot inject markup (#22). The only HTML rendered comes from ui/theme.py (escaped, fixed tones).
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402
import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from ui import theme  # noqa: E402
from ui.api_client import ApiClient, ApiError  # noqa: E402

SECTION_LABELS = {"who": "Who", "what": "What", "when": "When", "where": "Where", "why": "Why"}
DOCUMENT_TYPES = ["national_id", "passport", "driving_licence", "utility_bill", "other"]  # type only, never a number
KYC_STATUSES = ["pending", "verified", "expired"]
TABS = ["Findings", "Sanctions screening", "SAR drafts", "Customer onboarding (KYC)", "Guardrails"]
ATTRIBUTE_LABELS = {"name": "Name", "address": "Address", "image": "Photo (image)", "document": "Document (context)"}


@st.cache_resource
def default_client() -> ApiClient:
    return ApiClient()


def get_client() -> ApiClient:
    """A client placed in session state wins (used by tests); otherwise the shared HTTP client."""
    return st.session_state.get("api_client") or default_client()


def narrative_text(payload: dict) -> str:
    sections = payload["narrative"]
    return "\n".join(f"{label}: {sections.get(key, '')}" for key, label in SECTION_LABELS.items())


def render_sidebar() -> tuple[str, str]:
    """Identity inputs (analyst first, officer second) and the mode pill. Returns (analyst_id, officer_id)."""
    with st.sidebar:
        theme.brand()
        st.header("Identity")
        analyst_id = st.text_input("Analyst ID", value="analyst-1")
        officer_id = st.text_input("Compliance Officer ID", value="")
        st.caption("Officer actions are accepted only for IDs in COMPLIANCE_OFFICERS on the API.")
        if officer_id:
            theme.show_pills(theme.pill("Officer mode", "ok", "\u2713"))
        else:
            theme.show_pills(theme.pill("Analyst mode", "info", "\u25cf"))
        st.header("How it works")
        st.markdown(
            "1. Detect typologies and screen counterparties.\n"
            "2. An analyst drafts a SAR from masked data.\n"
            "3. A Compliance Officer reviews, edits and approves.\n"
            "4. The approved SAR is recorded as filed internally."
        )
    return analyst_id, officer_id


def render_header() -> None:
    st.title("AML/KYC Investigation Assistant")
    theme.show_subtitle("Detect, investigate and draft suspicious activity reports with a human in the loop.")
    theme.show_pills(
        theme.pill("Synthetic data only", "info"),
        theme.pill("Identifiers masked before any model call", "ok"),
        theme.pill("Officer approval required", "warn"),
    )


def render_findings(findings: list[dict], screening: list[dict], transactions: list[dict]) -> None:
    st.subheader("Detected typologies")
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Flagged accounts", len({f["account_id"] for f in findings}))
    m2.metric("Typology findings", len(findings))
    m3.metric("High severity", sum(1 for f in findings if f["severity"] == "high"))
    m4.metric("Sanctions / PEP hits", len(screening))
    shown = findings
    if findings:
        chosen = st.multiselect("Filter by account", sorted({f["account_id"] for f in findings}))
        shown = [f for f in findings if f["account_id"] in chosen] if chosen else findings
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Account": f["account_id"],
                        "Typology": theme.nice(f["typology"]),
                        "Severity": theme.nice(f["severity"]),
                        "Transactions": ", ".join(f["txn_ids"]),
                        "First seen": f.get("first_timestamp", ""),
                        "Last seen": f.get("last_timestamp", ""),
                        "Summary": f["summary"],
                    }
                    for f in shown
                ]
            ),
            width="stretch",
            hide_index=True,
        )
    else:
        st.info("No typologies detected.")
    with st.expander("Transactions (masked)", expanded=False):
        st.dataframe(pd.DataFrame(transactions), width="stretch", hide_index=True)


def render_screening(screening: list[dict]) -> None:
    st.subheader("Counterparty screening hits")
    if not screening:
        st.info("No sanctions or PEP hits at the configured threshold.")
        return
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "Account": h["account_id"],
                    "Transaction": h["txn_id"],
                    "Counterparty": h["counterparty"],
                    "List entry": h["entity_name"],
                    "Score": round(h["score"], 3),
                    "Match": theme.nice(h["match_type"]),
                }
                for h in screening
            ]
        ),
        width="stretch",
        hide_index=True,
        column_config={"Score": st.column_config.ProgressColumn("Score", min_value=0.0, max_value=1.0, format="%.3f")},
    )


def render_sar_tab(client: ApiClient, findings: list[dict], analyst_id: str, officer_id: str) -> None:
    accounts = sorted({f["account_id"] for f in findings})
    if not accounts:
        st.info("No flagged accounts, so there is nothing to draft.")
        return
    with st.container(border=True):
        st.markdown("**New investigation**")
        pick, go = st.columns([3, 1], vertical_alignment="bottom")
        account = pick.selectbox("Flagged account", accounts)
        if go.button("Investigate and draft SAR", type="primary"):
            try:
                with st.spinner("Running the three-agent pipeline..."):
                    case = client.create_case(account, analyst_id)
                st.success(f"Case {case['case_id']} drafted via {case['payload']['provider']}. Awaiting approval.")
            except ApiError as exc:
                st.error(f"Draft rejected ({exc.status}): {exc.detail}")
            except httpx.HTTPError as exc:  # provider failure or timeout; do not echo details
                st.error(f"Draft failed: {type(exc).__name__}")

    viewer, role = (officer_id, "officer") if officer_id else (analyst_id, "analyst")
    try:
        cases = client.list_cases(viewer, role)
    except (ApiError, httpx.HTTPError):
        cases = []
    if not cases:
        st.info("No cases yet. Pick a flagged account and draft one.")
        return
    counts: dict[str, int] = {}
    for c in cases:
        key = "filed" if c["filed"] else c["payload"]["status"]
        counts[key] = counts.get(key, 0) + 1
    theme.show_pills(
        *(
            theme.pill(f"{theme.STATUS_LABEL.get(k, theme.nice(k))}: {n}", theme.STATUS_TONE.get(k, "neutral"))
            for k, n in counts.items()
        )
    )
    for case in cases[::-1]:
        render_case(case, client, officer_id)


def render_case(case: dict, client: ApiClient, officer_id: str) -> None:
    payload, case_id = case["payload"], case["case_id"]
    status = "filed" if case["filed"] else payload["status"]
    with st.container(border=True):
        st.markdown(f"**Case {case_id}** \u00b7 account {case['account_id']}")
        theme.show_pills(
            theme.pill(theme.STATUS_LABEL.get(status, theme.nice(status)), theme.STATUS_TONE.get(status, "neutral")),
            theme.pill(f"Drafted via {payload['provider']}", "warn" if payload["provider"] != "claude" else "info"),
        )
        theme.show_stepper(status)
        st.caption(
            f"{case['elapsed_s']} s \u00b7 provider {payload['provider']} \u00b7 drafted by {payload['drafted_by']} \u00b7 "
            + " ".join(payload["labels"])
        )
        for key, label in SECTION_LABELS.items():
            st.text(f"{label}: {payload['narrative'].get(key, '')}")
        st.caption(f"Cited: {', '.join(payload['cited_txn_ids'])}")

        def act(call, *args) -> None:
            try:
                call(*args)
                st.rerun()
            except ApiError as exc:
                st.error(f"{exc.status}: {exc.detail}")

        if payload["status"] == "pending_officer_approval":
            if not officer_id:
                st.caption("Waiting for a Compliance Officer to review this draft.")
            else:
                if st.toggle("Edit narrative (officer)", key=f"edit-on-{case_id}"):
                    st.caption("Edits are re-checked by the guardrails: citations, identifiers and links.")
                    text = st.text_area("Narrative", value=narrative_text(payload), height=220, key=f"text-{case_id}")
                    if st.button("Save edit", key=f"save-{case_id}"):
                        act(client.edit, case_id, officer_id, text)
                col_a, col_b = st.columns(2)
                if col_a.button("Approve", key=f"approve-{case_id}", type="primary"):
                    act(client.approve, case_id, officer_id)
                if col_b.button("Reject", key=f"reject-{case_id}"):
                    act(client.reject, case_id, officer_id)

        if payload["status"] == "approved":
            if not case["filed"]:
                if officer_id and st.button("Record as filed (internal)", key=f"file-{case_id}"):
                    act(client.file, case_id, officer_id)
            else:
                st.info(f"Filed internally by {case['filed_by']}. Nothing was sent to a regulator.")
            if officer_id:
                try:
                    st.download_button(
                        "Export approved SAR",
                        data=client.export(case_id, officer_id),
                        file_name=f"sar_{case_id}.txt",
                        key=f"export-{case_id}",
                    )
                except ApiError:
                    pass  # not a listed officer

        if officer_id:
            with st.expander("Erase case data"):
                sure = st.checkbox("I understand this cannot be undone", key=f"erase-ok-{case_id}")
                if st.button("Erase case data", key=f"erase-{case_id}", disabled=not sure):
                    act(client.erase, case_id, officer_id)

        with st.expander("Audit trail"):
            try:
                events = client.audit(case_id, officer_id or payload["drafted_by"], "officer" if officer_id else "analyst")
            except (ApiError, httpx.HTTPError) as exc:
                st.caption(f"Audit trail unavailable: {exc.detail if isinstance(exc, ApiError) else type(exc).__name__}")
                events = []
            if events:
                st.dataframe(
                    pd.DataFrame(
                        [
                            {
                                "Time (UTC)": e["timestamp"],
                                "Action": theme.nice(e["action"].replace(".", "_")),
                                "Actor": e["actor_id"],
                                "Status": theme.nice(e["status"]),
                            }
                            for e in events
                        ]
                    ),
                    width="stretch",
                    hide_index=True,
                )
            else:
                st.caption("No audit events recorded.")

        with st.expander("Draft JSON (AI label and HITL flag)"):
            st.json(payload)


def render_guardrails(client: ApiClient, analyst_id: str) -> None:
    """Guardrail status from GET /guardrails. Plain text and dataframes only (no st.json)."""
    st.subheader("Guardrail controls")
    try:
        data = client.guardrails(analyst_id)
    except (ApiError, httpx.HTTPError) as exc:
        detail = exc.detail if isinstance(exc, ApiError) else type(exc).__name__
        st.warning(f"Guardrail status unavailable: {detail}")
        return
    controls = data.get("controls", [])
    startup = data.get("startup", {}) or {}
    checks = startup.get("checks", [])
    passing = sum(1 for c in checks if c.get("status") == "ok")
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Controls", len(controls))
    m2.metric("Run on every model call", sum(1 for c in controls if c.get("per_request")))
    m3.metric("Startup checks passing", f"{passing} of {len(checks)}")
    m4.metric("Route limit", f"{data.get('rate_limit_per_min', '?')} / min")
    assigned = str(data.get("account_assignment", ""))
    theme.show_pills(
        theme.pill(f"Account assignment: {assigned}", "ok" if assigned == "configured" else "warn"),
        theme.pill(
            "Startup guards enforced" if startup.get("enforce") else "Startup guards: warn only",
            "ok" if startup.get("enforce") else "warn",
        ),
        theme.pill(
            "Image screening on" if data.get("image_screening_enabled") else "Image screening off",
            "ok" if data.get("image_screening_enabled") else "neutral",
        ),
    )
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "ID": c["id"],
                    "Layer": theme.LAYER_LABEL.get(c["layer"], c["layer"]),
                    "Control": c["name"],
                    "Phase": theme.nice(str(c["phase"])),
                    "Every model call": "Yes" if c.get("per_request") else "No",
                    "Also enforced by": c.get("enforced_by", ""),
                }
                for c in controls
            ]
        ),
        width="stretch",
        hide_index=True,
    )
    st.subheader("Startup checks")
    if checks:
        st.dataframe(
            pd.DataFrame(
                [
                    {"Control": c["control"], "Check": c["name"], "Status": theme.nice(c["status"]), "Detail": c["detail"]}
                    for c in checks
                ]
            ),
            width="stretch",
            hide_index=True,
        )
    else:
        st.caption("No startup checks reported.")


def main() -> None:
    st.set_page_config(page_title="AML/KYC Investigation Assistant", layout="wide")
    theme.inject()
    render_header()
    client = get_client()
    analyst_id, officer_id = render_sidebar()

    try:
        findings = client.findings(analyst_id)
        screening = client.screening(analyst_id)
        transactions = client.transactions(analyst_id)
    except (ApiError, httpx.HTTPError) as exc:
        detail = exc.detail if isinstance(exc, ApiError) else type(exc).__name__
        st.error(f"API unavailable: {detail}")
        st.stop()

    tab_findings, tab_screening, tab_sar, tab_kyc, tab_guardrails = st.tabs(TABS)
    with tab_findings:
        render_findings(findings, screening, transactions)
    with tab_screening:
        render_screening(screening)
    with tab_sar:
        render_sar_tab(client, findings, analyst_id, officer_id)
    with tab_kyc:
        render_onboarding(client, analyst_id, officer_id)
    with tab_guardrails:
        render_guardrails(client, analyst_id)


def render_onboarding(client: ApiClient, analyst_id: str, officer_id: str) -> None:
    st.subheader("Customer onboarding screening")
    st.caption(
        "Synthetic data only. Name, address, photo and document are screened separately. "
        "A match is an alert for a human reviewer, not a finding of fact. No ID numbers are collected."
    )
    with st.form("kyc-form"):
        st.markdown("**Customer**")
        c1, c2 = st.columns(2)
        full_name = c1.text_input("Full name")
        mobile = c2.text_input("Mobile number (stored masked)")
        address = c1.text_input("Address")
        country = c2.text_input("Country code (two letters)", max_chars=2)
        st.markdown("**Document (type and dates only)**")
        d1, d2 = st.columns(2)
        document_type = d1.selectbox("Document type", DOCUMENT_TYPES, format_func=theme.nice)
        issuing_country = d2.text_input("Document issuing country (two letters)", max_chars=2)
        document_expiry = d1.text_input("Document expiry (YYYY-MM-DD)")
        kyc_status = d2.selectbox("KYC status", KYC_STATUSES, format_func=theme.nice)
        photo_file = st.file_uploader("Customer photo (PNG or JPEG, max 2 MB, synthetic only)", type=["png", "jpg", "jpeg"])
        submitted = st.form_submit_button("Screen customer", type="primary")

    if submitted:
        fields = {
            "full_name": full_name, "mobile": mobile, "address": address, "country": country,
            "document_type": document_type, "issuing_country": issuing_country,
            "document_expiry": document_expiry, "kyc_status": kyc_status,
        }
        photo = (photo_file.name, photo_file.getvalue(), photo_file.type) if photo_file else None
        try:
            with st.spinner("Screening..."):
                st.session_state.kyc_last = client.onboarding_screen(analyst_id, fields, photo)
        except ApiError as exc:
            st.error(f"Screening rejected ({exc.status}): {exc.detail}")
        except httpx.HTTPError as exc:
            st.error(f"Screening failed: {type(exc).__name__}")

    record = st.session_state.get("kyc_last")
    if not record:
        return
    result = record["result"]
    if result["alert"]:
        st.warning("Alert: at least one attribute matched. A human reviewer must decide.")
    else:
        st.success("No alert from name, address or photo screening. Review is still required before sign-off.")
    for note in result["notes"]:
        st.info(note)

    cols = st.columns(len(result["attributes"]))
    for col, attr in zip(cols, result["attributes"]):
        with col.container(border=True):
            st.markdown(f"**{ATTRIBUTE_LABELS.get(attr['attribute'], attr['attribute'])}**")
            tone = "danger" if attr["triggers_alert"] else ("ok" if attr["status"] == "no_match" else "neutral")
            theme.show_pills(theme.pill(theme.nice(attr["status"]), tone))
            st.caption("Raises an alert" if attr["triggers_alert"] else "No alert from this attribute")
            for m in attr["matches"]:
                st.text(f"{m['list_name']} ({m['entity_id']})")
                st.text(f"matched on: {m.get('matched_text', '')} · score {m['score']} · {m.get('match_type', '')}")
            if attr["note"]:
                st.text(attr["note"])

    with st.expander("Customer record (masked)"):
        st.json(record["customer"])

    kyc_id = record["id"]
    if record["decision"]:
        st.info(f"Decision: {record['decision']['decision']} by {record['decision']['by']}")
    elif officer_id and result["alert"]:
        col_a, col_b = st.columns(2)
        if col_a.button("Clear (officer)", key=f"kyc-clear-{kyc_id}"):
            st.session_state.kyc_last = _decide(client, kyc_id, officer_id, "clear")
            st.rerun()
        if col_b.button("Escalate (officer)", key=f"kyc-escalate-{kyc_id}"):
            st.session_state.kyc_last = _decide(client, kyc_id, officer_id, "escalate")
            st.rerun()
    if officer_id:
        with st.expander("Erase onboarding record"):
            sure = st.checkbox("I understand this cannot be undone", key=f"kyc-erase-ok-{kyc_id}")
            if st.button("Erase onboarding record and photo", key=f"kyc-erase-{kyc_id}", disabled=not sure):
                try:
                    client.onboarding_erase(kyc_id, officer_id)
                    st.session_state.pop("kyc_last", None)
                    st.rerun()
                except ApiError as exc:
                    st.error(f"{exc.status}: {exc.detail}")


def _decide(client: ApiClient, kyc_id: str, officer_id: str, decision: str) -> dict:
    try:
        return client.onboarding_decide(kyc_id, officer_id, decision)
    except ApiError as exc:
        st.error(f"{exc.status}: {exc.detail}")
        return st.session_state.kyc_last


main()  # Streamlit executes this file as a script on every interaction
