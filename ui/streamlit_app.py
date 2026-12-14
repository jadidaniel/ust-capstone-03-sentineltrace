"""AML/KYC Investigation Assistant (Streamlit review screen, FR-08).

Run from the repo root (API first):
    uvicorn app.api:create_app --factory --port 8000
    streamlit run ui/streamlit_app.py

The UI is a client of the FastAPI service (ui/api_client.py). It never calls a model, the
pipeline, or the ledger directly. Users sign in with a user name and password; the API decides the
role and the UI only shows what that role may do. All text is shown as plain text (no unsafe HTML), so
model output cannot inject markup (#22). The only HTML rendered comes from ui/theme.py (escaped, fixed tones).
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

APP_TITLE = "AML/KYC Investigation Assistant"
SECTION_LABELS = {"who": "Who", "what": "What", "when": "When", "where": "Where", "why": "Why"}
DOCUMENT_TYPES = ["national_id", "passport", "driving_licence", "utility_bill", "other"]  # type only, never a number
KYC_STATUSES = ["pending", "verified", "expired"]
TABS = ["Findings", "Sanctions screening", "SAR drafts", "Customer onboarding (KYC)"]
ATTRIBUTE_LABELS = {"name": "Name", "address": "Address", "image": "Photo (image)", "document": "Document (context)"}
ROLE_TEXT = {"analyst": "Analyst", "officer": "Compliance Officer"}


def get_client() -> ApiClient:
    """One client per browser session (it holds that user's token). Tests place theirs in session state."""
    if "api_client" not in st.session_state:
        st.session_state["api_client"] = ApiClient()
    return st.session_state["api_client"]


def narrative_text(payload: dict) -> str:
    sections = payload["narrative"]
    return "\n".join(f"{label}: {sections.get(key, '')}" for key, label in SECTION_LABELS.items())


def sign_out(client: ApiClient, notice: str = "") -> None:
    client.logout()
    for key in [k for k in st.session_state if k != "api_client"]:
        del st.session_state[key]
    if notice:
        st.session_state["login_notice"] = notice
    st.rerun()


def render_login(client: ApiClient) -> None:
    """Sign-in page. The API checks the password and decides the role; nothing here chooses one."""
    theme.hide_sidebar()
    theme.inject_login()
    _, centre, _ = st.columns([1, 1.1, 1])
    with centre:
        st.markdown(theme.login_wordmark(), unsafe_allow_html=True)
        st.title(APP_TITLE)
        theme.show_subtitle("Sign in to review flagged accounts and suspicious activity reports.")
        if notice := st.session_state.pop("login_notice", ""):
            st.info(notice)
        with st.form("sign-in", border=True):
            username = st.text_input("User name", autocomplete="username")
            password = st.text_input("Password", type="password", autocomplete="current-password")
            submitted = st.form_submit_button("Sign in", type="primary", use_container_width=True)
        if submitted:
            try:
                client.login(username.strip(), password)
                st.rerun()
            except ApiError as exc:
                st.error(exc.detail if exc.status in (401, 429) else f"Sign-in failed ({exc.status})")
            except httpx.HTTPError:
                st.error("The service is not reachable. Check that the API is running and try again.")
        st.markdown(
            '<div class="login-note">Demo accounts: analyst-1, analyst-2, officer-1, officer-2.<br>'
            "Synthetic data only.</div>",
            unsafe_allow_html=True,
        )


def render_sidebar(client: ApiClient) -> None:
    with st.sidebar:
        theme.brand()
        theme.show_user_card(client.display_name, ROLE_TEXT.get(client.role, client.role), client.user_id)
        if st.button("Sign out", key="sign-out", use_container_width=True):
            sign_out(client)
        with st.expander("How it works"):
            st.markdown(
                "1. Detect typologies and screen counterparties.\n"
                "2. An analyst drafts a SAR from masked data.\n"
                "3. A Compliance Officer reviews, edits and approves.\n"
                "4. The approved SAR is recorded as filed internally."
            )
        theme.show_side_note(
            "Synthetic data only. Identifiers are masked before any model call. "
            "A Compliance Officer must approve every report."
        )


def render_header() -> None:
    st.title(APP_TITLE)
    theme.show_subtitle("Detect, investigate and draft suspicious activity reports with a human in the loop.")


def render_findings(findings: list[dict], screening: list[dict], transactions: list[dict]) -> None:
    st.subheader("Detected typologies")
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Flagged accounts", len({f["account_id"] for f in findings}))
    m2.metric("Typology findings", len(findings))
    m3.metric("High severity", sum(1 for f in findings if f["severity"] == "high"))
    m4.metric("Sanctions / PEP hits", len(screening))
    shown = findings
    if findings:
        f_account, f_typology, f_severity = st.columns(3)
        chosen = f_account.multiselect("Filter by account", sorted({f["account_id"] for f in findings}))
        typologies = sorted({f["typology"] for f in findings})
        chosen_types = f_typology.multiselect("Filter by typology", typologies, format_func=theme.nice)
        severities = [s for s in ("high", "medium", "low") if any(f["severity"] == s for f in findings)]
        chosen_sev = f_severity.multiselect("Filter by severity", severities, format_func=theme.nice)
        shown = [
            f
            for f in findings
            if (not chosen or f["account_id"] in chosen)
            and (not chosen_types or f["typology"] in chosen_types)
            and (not chosen_sev or f["severity"] in chosen_sev)
        ]
        st.caption(f"Showing {len(shown)} of {len(findings)} findings")
        table = pd.DataFrame(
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
            )
        st.dataframe(
            table.style.map(theme.severity_cell, subset=["Severity"]),
            width="stretch",
            hide_index=True,
            column_config={"Summary": st.column_config.TextColumn("Summary", width="large")},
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
    f_account, f_match = st.columns(2)
    chosen = f_account.multiselect("Filter by account", sorted({h["account_id"] for h in screening}), key="screen_account")
    match_types = sorted({h["match_type"] for h in screening})
    chosen_match = f_match.multiselect("Filter by match type", match_types, format_func=theme.nice, key="screen_match")
    shown = [
        h
        for h in screening
        if (not chosen or h["account_id"] in chosen) and (not chosen_match or h["match_type"] in chosen_match)
    ]
    st.caption(f"Showing {len(shown)} of {len(screening)} hits")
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
                for h in shown
            ]
        ),
        width="stretch",
        hide_index=True,
        column_config={"Score": st.column_config.ProgressColumn("Score", min_value=0.0, max_value=1.0, format="%.3f")},
    )


def render_sar_tab(client: ApiClient, findings: list[dict], screening: list[dict], transactions: list[dict]) -> None:
    accounts = sorted({f["account_id"] for f in findings})
    if not accounts:
        st.info("No flagged accounts, so there is nothing to draft.")
        return
    with st.container(border=True):
        st.markdown("**New investigation**")
        pick, go = st.columns([3, 2], vertical_alignment="bottom")
        account = pick.selectbox("Flagged account", accounts)
        if go.button("Investigate and draft SAR", type="primary"):
            try:
                with st.spinner("Running the three-agent pipeline..."):
                    case = client.create_case(account)
                st.success(f"Case {case['case_id']} drafted via {case['payload']['provider']}. Awaiting approval.")
            except ApiError as exc:
                st.error(f"Draft rejected ({exc.status}): {exc.detail}")
            except httpx.HTTPError as exc:  # provider failure or timeout; do not echo details
                st.error(f"Draft failed: {type(exc).__name__}")

    try:
        cases = client.list_cases()
    except (ApiError, httpx.HTTPError):
        cases = []
    if not cases:
        st.info("No cases yet. Pick a flagged account and draft one.")
        return
    counts: dict[str, int] = {}
    for c in cases:
        key = "filed" if c["filed"] else c["payload"]["status"]
        counts[key] = counts.get(key, 0) + 1
    st.caption(" \u00b7 ".join(f"{theme.STATUS_LABEL.get(k, theme.nice(k))}: {n}" for k, n in counts.items()))
    for case in cases[::-1]:
        render_case(case, client, findings, screening, transactions)


def render_evidence(account: str, cited: list[str], findings: list[dict], screening: list[dict], transactions: list[dict]) -> None:
    """Evidence beside the narrative, from data the page already loaded."""
    ledger = {t["txn_id"]: t for t in transactions}
    st.markdown("**Evidence**")
    found = [ledger[i] for i in cited if i in ledger]
    if found:
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Transaction": t["txn_id"],
                        "Date": t.get("date", ""),
                        "Counterparty": t.get("counterparty", ""),
                        "Amount (USD)": t.get("amount_usd", ""),
                    }
                    for t in found
                ]
            ),
            width="stretch",
            hide_index=True,
        )
    st.caption(f"Cited: {', '.join(cited)}")
    if any(i not in ledger for i in cited):
        st.caption("Some cited transactions are not in the ledger.")
    hits = [h for h in screening if h["account_id"] == account]
    st.caption(f"Screening hits for this account: {len(hits)}" + "".join(f" \u00b7 {h['entity_name']} ({h['txn_id']})" for h in hits))
    for f in findings:
        if f["account_id"] == account:
            st.caption(f"{theme.nice(f['typology'])} ({theme.nice(f['severity'])}): {f['summary']}")


def render_case(case: dict, client: ApiClient, findings: list[dict], screening: list[dict], transactions: list[dict]) -> None:
    officer = client.is_officer
    payload, case_id = case["payload"], case["case_id"]
    status = "filed" if case["filed"] else payload["status"]
    with st.container(border=True):
        head, badge = st.columns([4, 1], vertical_alignment="center")
        head.markdown(theme.case_heading(case_id, case["account_id"]), unsafe_allow_html=True)
        badge.markdown(
            '<div style="text-align:right">'
            + theme.pill(theme.STATUS_LABEL.get(status, theme.nice(status)), theme.STATUS_TONE.get(status, "neutral"))
            + "</div>",
            unsafe_allow_html=True,
        )
        theme.show_stepper(status)
        st.caption(
            f"Drafted via {payload['provider']} in {case['elapsed_s']} s \u00b7 drafted by {payload['drafted_by']} \u00b7 "
            + " ".join(payload["labels"])
        )

        def act(call, *args) -> None:
            try:
                call(*args)
                st.rerun()
            except ApiError as exc:
                st.error(f"{exc.status}: {exc.detail}")

        if payload["status"] == "pending_officer_approval":
            if not officer:
                st.caption("Waiting for a Compliance Officer to review this draft.")
            else:
                if st.toggle("Edit narrative (officer)", key=f"edit-on-{case_id}"):
                    st.caption("Edits are re-checked by the guardrails: citations, identifiers and links.")
                    text = st.text_area("Narrative", value=narrative_text(payload), height=220, key=f"text-{case_id}")
                    if st.button("Save edit", key=f"save-{case_id}"):
                        act(client.edit, case_id, text)
                col_a, col_b = st.columns(2)
                if col_a.button("Approve", key=f"approve-{case_id}", type="primary"):
                    act(client.approve, case_id)
                if col_b.button("Reject", key=f"reject-{case_id}"):
                    act(client.reject, case_id)

        if payload["status"] == "approved":
            if not case["filed"]:
                if officer and st.button("Record as filed (internal)", key=f"file-{case_id}"):
                    act(client.file, case_id)
            else:
                st.info(f"Filed internally by {case['filed_by']}. Nothing was sent to a regulator.")
            if officer:
                try:
                    st.download_button(
                        "Export approved SAR",
                        data=client.export(case_id),
                        file_name=f"sar_{case_id}.txt",
                        key=f"export-{case_id}",
                    )
                except ApiError:
                    pass  # not a listed officer

        left, right = st.columns([3, 2])
        with left:
            st.markdown("**Narrative**")
            for key, label in SECTION_LABELS.items():
                st.text(f"{label}: {payload['narrative'].get(key, '')}")
        with right:
            render_evidence(case["account_id"], payload["cited_txn_ids"], findings, screening, transactions)

        if officer:
            with st.expander("Erase case data"):
                sure = st.checkbox("I understand this cannot be undone", key=f"erase-ok-{case_id}")
                if st.button("Erase case data", key=f"erase-{case_id}", disabled=not sure):
                    act(client.erase, case_id)

        with st.expander("Audit trail"):
            try:
                events = client.audit(case_id)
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

        with st.expander("Technical record (AI label and review flag)"):
            st.json(payload)


def main() -> None:
    st.set_page_config(page_title=APP_TITLE, layout="wide")
    theme.inject()
    client = get_client()
    if not client.signed_in:
        render_login(client)
        st.stop()
    render_sidebar(client)
    render_header()

    try:
        findings = client.findings()
        screening = client.screening()
        transactions = client.transactions()
    except ApiError as exc:
        if exc.status == 401:
            sign_out(client, "Your session has ended. Please sign in again.")
        st.error(f"API unavailable: {exc.detail}")
        st.stop()
    except httpx.HTTPError as exc:
        st.error(f"API unavailable: {type(exc).__name__}")
        st.stop()

    tab_findings, tab_screening, tab_sar, tab_kyc = st.tabs(TABS)
    with tab_findings:
        render_findings(findings, screening, transactions)
    with tab_screening:
        render_screening(screening)
    with tab_sar:
        render_sar_tab(client, findings, screening, transactions)
    with tab_kyc:
        render_onboarding(client)


def render_onboarding(client: ApiClient) -> None:
    officer = client.is_officer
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
                st.session_state.kyc_last = client.onboarding_screen(fields, photo)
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
            st.markdown(theme.nice(attr["status"]))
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
    elif officer and result["alert"]:
        col_a, col_b = st.columns(2)
        if col_a.button("Clear (officer)", key=f"kyc-clear-{kyc_id}"):
            st.session_state.kyc_last = _decide(client, kyc_id, "clear")
            st.rerun()
        if col_b.button("Escalate (officer)", key=f"kyc-escalate-{kyc_id}"):
            st.session_state.kyc_last = _decide(client, kyc_id, "escalate")
            st.rerun()
    if officer:
        with st.expander("Erase onboarding record"):
            sure = st.checkbox("I understand this cannot be undone", key=f"kyc-erase-ok-{kyc_id}")
            if st.button("Erase onboarding record and photo", key=f"kyc-erase-{kyc_id}", disabled=not sure):
                try:
                    client.onboarding_erase(kyc_id)
                    st.session_state.pop("kyc_last", None)
                    st.rerun()
                except ApiError as exc:
                    st.error(f"{exc.status}: {exc.detail}")


def _decide(client: ApiClient, kyc_id: str, decision: str) -> dict:
    try:
        return client.onboarding_decide(kyc_id, decision)
    except ApiError as exc:
        st.error(f"{exc.status}: {exc.detail}")
        return st.session_state.kyc_last


main()  # Streamlit executes this file as a script on every interaction
