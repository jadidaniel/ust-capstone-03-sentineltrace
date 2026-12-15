"""AML/KYC Investigation Assistant (Streamlit review screen, FR-08).

Run from the repo root (API first):
    uvicorn app.api:create_app --factory --port 8000
    streamlit run ui/streamlit_app.py

The UI is a client of the FastAPI service (ui/api_client.py). It never calls a model, the
pipeline, or the ledger directly. Users sign in with a user name and password; the API decides the
role and the UI only shows what that role may do. All text is shown as plain text (no unsafe HTML), so
model output cannot inject markup (#22). The only HTML rendered comes from ui/theme.py (escaped, fixed tones).
"""

import io
import re
import sys
import time
import unicodedata
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402
import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402
from PIL import Image, UnidentifiedImageError  # noqa: E402

from ui import theme  # noqa: E402
from ui.api_client import ApiClient, ApiError  # noqa: E402

APP_TITLE = "AML/KYC Investigation Assistant"
SECTION_LABELS = {"who": "Who", "what": "What", "when": "When", "where": "Where", "why": "Why"}
DOCUMENT_TYPES = ["national_id", "passport", "driving_licence", "utility_bill", "other"]  # type only, never a number
DOCUMENT_LABELS = {"pan_card": "PAN card", "aadhaar_card": "Aadhaar card"}  # document types, never numbers
KYC_STATUSES = ["pending", "verified", "expired"]
ID_VERIFICATION = ["not_checked", "verified_out_of_band", "failed"]
ID_VERIFICATION_HELP = "Do not enter ID numbers anywhere; they are not collected."
PHOTO_MAX_BYTES = 2 * 1024 * 1024
PHOTO_MIN_SIDE = 200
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
        slot = st.empty()  # the whole sign-in page lives here so it can be swapped out the moment sign-in works
        with slot.container():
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
                except ApiError as exc:
                    st.error(exc.detail if exc.status in (401, 429) else f"Sign-in failed ({exc.status})")
                except httpx.HTTPError:
                    st.error("The service is not reachable. Check that the API is running and try again.")
                else:
                    slot.empty()  # no lingering form while the workspace loads
                    theme.show_working("Signing you in…", slot)
                    st.rerun()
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


PROVIDER_PILLS = {
    ("claude", "ready"): ("Claude ready", "ok"),
    ("claude", "recovering"): ("Claude recovering", "warn"),
    ("claude", "circuit_open"): ("Claude paused, using Ollama", "warn"),
    ("claude", "not_configured"): ("Claude not configured", "danger"),
    ("ollama", "up"): ("Ollama fallback up", "ok"),
    ("ollama", "down"): ("Ollama fallback down", "warn"),
}
PROVIDER_CACHE_S = 30


def load_ledger_views(client: ApiClient) -> tuple[list[dict], list[dict], list[dict]]:
    """Findings, screening hits and masked transactions. Not cached: every run re-checks the session token."""
    return client.findings(), client.screening(), client.transactions()


def provider_pills(status: dict[str, str]) -> list[str]:
    """One pill per provider; an unrecognised word shows as a neutral 'unknown', never raw server text."""
    return [
        theme.pill(*PROVIDER_PILLS.get((name, status.get(name, "")), (f"{name.title()} status unknown", "neutral")))
        for name in ("claude", "ollama")
    ]


def render_header(client: ApiClient | None = None) -> None:
    st.title(APP_TITLE)
    theme.show_subtitle("Detect, investigate and draft suspicious activity reports with a human in the loop.")
    if client is None:
        return
    cached = st.session_state.get("provider_status")
    if not cached or time.time() - cached[0] > PROVIDER_CACHE_S:
        try:
            status = client.provider_status()
        except (ApiError, httpx.HTTPError):
            status = {}
        cached = st.session_state["provider_status"] = (time.time(), status)
    theme.show_pills(*provider_pills(cached[1]))


TXN_HEADERS = {
    "txn_id": "Transaction ID",
    "date": "Date",
    "account_id": "Account",
    "counterparty": "Counterparty",
    "txn_type": "Type",
    "amount_usd": "Amount (USD)",
    "channel": "Channel",
    "memo": "Memo",
}


def transactions_frame(transactions: list[dict], accounts: list[str] | None = None) -> pd.DataFrame:
    """Masked ledger rows with readable headers, optionally limited to the chosen accounts."""
    rows = [t for t in transactions if not accounts or t.get("account_id") in accounts]
    frame = pd.DataFrame(rows)
    if frame.empty:
        return pd.DataFrame(columns=list(TXN_HEADERS.values()))
    ordered = [c for c in TXN_HEADERS if c in frame.columns] + [c for c in frame.columns if c not in TXN_HEADERS]
    frame = frame[ordered].rename(columns={c: TXN_HEADERS.get(c, theme.nice(c)) for c in ordered})
    if "Type" in frame:
        frame["Type"] = frame["Type"].map(lambda v: theme.nice(str(v).lower()))
    return frame


def finding_summary(finding: dict, screening: list[dict]) -> str:
    """Finding summary; for sanctions findings it also names the list entry matched by each transaction."""
    if not str(finding.get("typology", "")).startswith("sanctions"):
        return finding["summary"]
    ids = set(finding.get("txn_ids", []))
    matched = [
        f"{h['txn_id']} matched {h['entity_name']} ({h['match_type']} {h['score']:.2f})"
        for h in screening
        if h["account_id"] == finding["account_id"] and h["txn_id"] in ids
    ]
    return finding["summary"] + (": " + "; ".join(matched) if matched else "")


def customer_pairs(customer: dict) -> list[tuple[str, str]]:
    """Labelled fields for the masked customer record (never the raw JSON)."""
    return [
        ("Full name", customer.get("full_name", "")),
        ("Mobile (masked)", customer.get("mobile", "")),
        ("Address", customer.get("address", "")),
        ("Country", customer.get("country", "")),
        ("Document", document_label(customer.get("document_type", "")) if customer.get("document_type") else ""),
        ("Issuing country", customer.get("issuing_country", "")),
        ("Document expiry", customer.get("document_expiry", "")),
        ("KYC status", theme.nice(customer.get("kyc_status", "")) if customer.get("kyc_status") else ""),
        ("ID verification", theme.nice(customer.get("id_verification", "")) if customer.get("id_verification") else ""),
    ]


def review_pairs(payload: dict, case: dict) -> list[tuple[str, str]]:
    """Labelled facts about how a draft was made and who must review it (instead of the raw JSON)."""
    status = "filed" if case.get("filed") else payload.get("status", "")
    return [
        ("AI-generated", "Yes" if payload.get("ai_generated") else "No"),
        ("Human review required", "Yes, a Compliance Officer must approve" if payload.get("requires_compliance_hitl") else "No"),
        ("Status", theme.STATUS_LABEL.get(status, theme.nice(status)) if status else ""),
        ("Drafted via", payload.get("provider", "")),
        ("Drafted by", payload.get("drafted_by", "")),
        ("Approved by", payload.get("approved_by") or ""),
        ("Labels", "; ".join(payload.get("labels", []))),
        ("Cited transactions", ", ".join(payload.get("cited_txn_ids", []))),
        ("Case", case.get("case_id", "")),
    ]


def selected_accounts(table: pd.DataFrame, rows: list[int]) -> list[str]:
    """Accounts of the grid rows the user selected (sorted, unique). Out-of-range rows are ignored."""
    return sorted({str(table.iloc[i]["Account"]) for i in rows if 0 <= i < len(table)})


def render_findings(findings: list[dict], screening: list[dict], transactions: list[dict]) -> None:
    st.subheader("Detected typologies")
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Flagged accounts", len({f["account_id"] for f in findings}))
    m2.metric("Typology findings", len(findings))
    m3.metric("High severity", sum(1 for f in findings if f["severity"] == "high"))
    m4.metric("Sanctions / PEP hits", len(screening))
    shown = findings
    picked: list[str] = []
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
                        "Summary": finding_summary(f, screening),
                    }
                    for f in theme.sort_findings(shown)
                ]
            )
        event = st.dataframe(
            table.style.map(theme.severity_cell, subset=["Severity"]),
            width="stretch",
            hide_index=True,
            column_config={"Summary": st.column_config.TextColumn("Summary", width="large")},
            on_select="rerun",
            selection_mode="multi-row",
            key="findings_grid",
        )
        picked = selected_accounts(table, list(event.selection.rows))
    else:
        st.info("No typologies detected.")
    with st.expander("Transactions (masked)", expanded=bool(picked)):
        frame = transactions_frame(transactions, picked)
        if picked:
            st.caption(
                f"Showing {len(frame)} of {len(transactions)} transactions for {', '.join(picked)}. "
                "Clear the row selection above to see every account."
            )
        else:
            st.caption(f"Showing all {len(frame)} transactions. Select a row above to see only that account's.")
        st.dataframe(
            frame,
            width="stretch",
            hide_index=True,
            column_config={
                "Amount (USD)": st.column_config.NumberColumn("Amount (USD)", format="$%.2f"),
                "Memo": st.column_config.TextColumn("Memo", width="large"),
            },
        )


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
    st.caption(
        f"Showing {len(shown)} of {len(screening)} hits. Each row is one transaction; the Findings tab groups "
        "the same hits by account."
    )
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "Account": h["account_id"],
                    "Transaction": h["txn_id"],
                    "Date": h.get("timestamp", ""),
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
        pick, go = st.columns([2, 2], vertical_alignment="bottom")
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

    render_draft_failures(client)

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


def render_draft_failures(client: ApiClient) -> None:
    """Drafts still missing a W after the automatic re-ask: read-only, never approvable or exportable."""
    try:
        failures = client.draft_failures()
    except (ApiError, httpx.HTTPError):
        return
    for item in failures[::-1]:
        fid = item["case_id"]
        with st.container(border=True):
            theme.show_callout(
                "danger",
                f"Needs revision: account {item['account_id']}",
                f"{item['reason']}. The model was asked once more and the draft is still incomplete. "
                "It cannot be approved or exported. Regenerate it, or dismiss it.",
            )
            st.caption(f"Drafted via {item['provider']} · case {fid} · read-only")
            for key, label in SECTION_LABELS.items():
                if item["sections"].get(key):
                    st.text(f"{label}: {item['sections'][key]}")
                else:
                    st.markdown(theme.pill(f"{label}: missing", "danger"), unsafe_allow_html=True)
            a, b = st.columns(2)
            if a.button("Regenerate draft", key=f"regen-{fid}", type="primary"):
                try:
                    with st.spinner("Running the three-agent pipeline..."):
                        client.create_case(item["account_id"])
                    st.rerun()
                except ApiError as exc:
                    st.error(f"Draft rejected ({exc.status}): {exc.detail}")
                except httpx.HTTPError as exc:
                    st.error(f"Draft failed: {type(exc).__name__}")
            if b.button("Dismiss", key=f"dismiss-{fid}"):
                try:
                    client.dismiss_draft_failure(fid)
                    st.rerun()
                except ApiError as exc:
                    st.error(f"{exc.status}: {exc.detail}")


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
                st.button(
                    "Export SAR (available after approval)",
                    key=f"export-locked-{case_id}",
                    disabled=True,
                    help="A Compliance Officer must approve this draft before it can be exported.",
                )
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

        with st.expander("Review record (AI label and review flag)"):
            theme.show_detail_card(review_pairs(payload, case))


def main() -> None:
    st.set_page_config(page_title=APP_TITLE, layout="wide")
    theme.inject()
    client = get_client()
    if not client.signed_in:
        render_login(client)
        st.stop()
    boot = st.empty()  # shown until the first data load finishes, so nothing stale is on screen
    theme.show_working("Loading your workspace…", boot)
    render_sidebar(client)
    render_header(client)

    try:
        findings, screening, transactions = load_ledger_views(client)
    except ApiError as exc:
        if exc.status == 401:
            sign_out(client, "Your session has ended. Please sign in again.")
        st.error(f"API unavailable: {exc.detail}")
        st.stop()
    except httpx.HTTPError as exc:
        st.error(f"API unavailable: {type(exc).__name__}")
        st.stop()

    boot.empty()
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
    render_onboarding_list(client)
    meta = onboarding_meta(client)
    errors: dict[str, str] = st.session_state.get("kyc_errors", {})
    today = date.today()
    # No st.form: the document type must rerun the page so the expiry and issuing-country fields follow it.
    with st.container(border=True):
        st.markdown("**Customer**")
        c1, c2 = st.columns(2)
        with c1:
            full_name = st.text_input("Full name", key="kyc-full_name")
            _field_error(errors, "full_name")
        with c2:
            mobile = st.text_input("Mobile number (stored masked)", key="kyc-mobile", placeholder="+91 98765 43210")
            _field_error(errors, "mobile")
        with c1:
            address = st.text_input("Address", key="kyc-address")
            _field_error(errors, "address")
        with c2:
            if meta:
                country = st.selectbox(
                    "Country", ["", *meta["country_codes"]], format_func=_country_label(meta), key="kyc-country"
                )
            else:
                country = st.text_input("Country code (two letters)", max_chars=2, key="kyc-country-text")
            _field_error(errors, "country")

        st.markdown("**Document (type and dates only)**")
        d1, d2 = st.columns(2)
        document_types = meta["document_types"] if meta else DOCUMENT_TYPES
        with d1:
            document_type = st.selectbox("Document type", document_types, format_func=document_label, key="kyc-document_type")
            _field_error(errors, "document_type")
        rule = (meta["doc_rules"].get(document_type) if meta else None) or {}
        with d2:
            issuing_rule = rule.get("issuing_country", "optional")
            if not meta:
                issuing_country = st.text_input("Document issuing country (two letters)", max_chars=2, key="kyc-issuing-text")
            elif issuing_rule == "IN":
                issuing_country = st.selectbox(
                    "Document issuing country", ["IN"], format_func=_country_label(meta), disabled=True, key="kyc-issuing-fixed"
                )
                st.caption(f"Always India for a {document_label(document_type)}.")
            else:
                issuing_country = st.selectbox(
                    "Document issuing country", ["", *meta["country_codes"]], format_func=_country_label(meta), key="kyc-issuing"
                )
            _field_error(errors, "issuing_country")
        expiry_rule = rule.get("expiry", "optional")
        with d1:
            if not meta:
                expiry = st.text_input("Document expiry (YYYY-MM-DD)", key="kyc-expiry-text")
            elif expiry_rule == "none":
                expiry = None
                st.caption(f"A {document_label(document_type)} has no expiry date.")
            else:
                expiry = st.date_input(
                    "Bill date" if expiry_rule == "recent_3m" else "Document expiry",
                    value=None,
                    min_value=date(today.year - 20, 1, 1),
                    max_value=date(today.year + 20, 12, 31),
                    format="YYYY-MM-DD",
                    key=f"kyc-expiry-{expiry_rule}",
                )
            _field_error(errors, "document_expiry")
        with d2:
            kyc_status = st.selectbox(
                "KYC status", (meta or {}).get("kyc_statuses") or KYC_STATUSES, format_func=theme.nice, key="kyc-kyc_status"
            )
            _field_error(errors, "kyc_status")
        id_verification = st.radio(
            "ID verification",
            (meta or {}).get("id_verification") or ID_VERIFICATION,
            format_func=theme.nice,
            horizontal=True,
            help=ID_VERIFICATION_HELP,
            key="kyc-id_verification",
        )
        _field_error(errors, "id_verification")

        photo_file = st.file_uploader(
            "Customer photo (PNG or JPEG, max 2 MB, synthetic only)", type=["png", "jpg", "jpeg"], key="kyc-photo"
        )
        photo_issue = ""
        if photo_file is not None:
            data = photo_file.getvalue()
            size, photo_issue = check_photo(data)
            p1, p2 = st.columns([1, 3])
            p1.image(data, width=160)
            if size:
                p2.caption(f"{size[0]} x {size[1]} px")
            if photo_issue:
                p2.error(photo_issue)
            else:
                p2.caption("Size and shape checks passed. Blur, brightness and blank-image checks run when you screen.")
        if not photo_issue:
            _field_error(errors, "photo")

        if st.button("Screen customer", type="primary", key="kyc-submit", disabled=bool(st.session_state.get("kyc_busy"))):
            fields = {
                "full_name": full_name, "mobile": mobile, "address": address, "country": country or "",
                "document_type": document_type, "issuing_country": issuing_country or "",
                "document_expiry": _date_text(expiry), "kyc_status": kyc_status, "id_verification": id_verification,
            }
            found = precheck_onboarding(fields, rule, today)
            if photo_issue:
                found["photo"] = photo_issue
            photo = (photo_file.name, photo_file.getvalue(), photo_file.type) if photo_file else None
            previous_id = (st.session_state.get("kyc_last") or {}).get("id")
            _submit_onboarding_once(client, fields, photo, found)
            if (st.session_state.get("kyc_last") or {}).get("id") != previous_id:
                _remember_customer_photo(photo)  # only for a new record, never re-attached to the previous one
            st.rerun()
        if notice := st.session_state.get("kyc_notice"):
            st.error(notice)

    record = st.session_state.get("kyc_last")
    if not record:
        return
    result = record["result"]
    if result["alert"]:
        triggers = alert_attribute_names(result["attributes"])
        theme.show_alert_banner(
            "Screening alert: manual review required",
            f"Matched on: {triggers or 'see the attributes below'}. A match is an alert for a human reviewer, "
            "not a finding of fact. A Compliance Officer must clear or escalate it.",
        )
    else:
        st.success("No alert from name, address or photo screening. Review is still required before sign-off.")
    for note in result["notes"]:
        st.info(note)

    cols = st.columns(len(result["attributes"]))
    for col, attr in zip(cols, result["attributes"]):
        with col.container(border=True):
            show_attribute_card(attr)

    render_face_comparison(client, record, result)

    st.markdown("**Customer (masked)**")
    theme.show_detail_card(customer_pairs(record["customer"]))

    kyc_id = record["id"]
    _render_kyc_decision(client, record, officer)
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


SIGNAL_LABELS = {
    "token_order": "Word order differs",
    "token": "Words match",
    "initial": "Initials",
    "initials": "Initials",
    "spelling": "Spelling variant",
    "phonetic": "Sounds alike",
    "normalised": "Titles and suffixes ignored",
    "components": "Address parts",
    "house_number": "House number",
    "postcode": "Postcode",
}


def attribute_label(attribute: str) -> str:
    return ATTRIBUTE_LABELS.get(attribute, theme.nice(str(attribute)))


def alert_attribute_names(attributes: list[dict]) -> str:
    """'Name, Photo (image)': the attributes whose ``triggers_alert`` is set, in display order."""
    return ", ".join(attribute_label(a["attribute"]) for a in attributes if a.get("triggers_alert"))


def match_percent(match: dict) -> str:
    """Score as a percentage from ``score`` or ``confidence`` (0-1; values above 1 are taken as percent)."""
    raw = match.get("score", match.get("confidence"))
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return "n/a"
    return f"{raw * 100 if raw <= 1 else raw:.0f}%"


def signal_label(signal: str) -> str:
    return SIGNAL_LABELS.get(signal, theme.nice(str(signal)))


def show_match(m: dict) -> None:
    """One match: list name and id, score, match type, matched text and the signals that fired as chips."""
    name = m.get("list_name", m.get("entity_id", "unknown"))
    ident = f" ({m['entity_id']})" if m.get("entity_id") and m.get("list_name") else ""
    st.markdown(f"**{name}**{ident}")
    chips = [theme.pill(match_percent(m), "danger")]
    if m.get("match_type"):
        chips.append(theme.pill(theme.nice(str(m["match_type"])), "info"))
    chips += [theme.pill(signal_label(s), "neutral") for s in (m.get("signals") or [])]
    theme.show_pills(*chips)
    if m.get("matched_text"):
        st.caption(f"Matched text: {m['matched_text']}")


def show_attribute_card(attr: dict) -> None:
    """Card body for one screened attribute, marked by status so an alert stands out."""
    alert = bool(attr.get("triggers_alert"))
    if alert:
        st.markdown('<span class="attr-alert-marker"></span>', unsafe_allow_html=True)  # styled red by the theme
    st.markdown(f"**{attribute_label(attr['attribute'])}**")
    status = str(attr.get("status", ""))
    tone = "danger" if alert else ("ok" if status == "no_match" else "neutral")
    theme.show_pills(theme.pill(("Alert: " if alert else "") + theme.nice(status), tone))
    st.caption("Raises an alert" if alert else "No alert from this attribute")
    for m in attr.get("matches") or []:
        show_match(m)
    if attr.get("note"):
        st.caption(attr["note"])


def _remember_customer_photo(photo: tuple[str, bytes, str] | None) -> None:
    """Keep the just-uploaded bytes in this session, tied to the new record id, for the face comparison.
    Held in session state only (the API does not serve customer photos back); never logged."""
    last = st.session_state.get("kyc_last")
    if photo and last and last.get("photo_stored"):
        st.session_state["kyc_photo"] = {"id": last["id"], "bytes": photo[1]}
    else:
        st.session_state.pop("kyc_photo", None)


def render_face_comparison(client: ApiClient, record: dict, result: dict) -> None:
    """Customer photo beside the watchlist reference photo for each image match, with score and threshold."""
    attr = next((a for a in result["attributes"] if a["attribute"] == "image"), None)
    matches = [m for m in (attr or {}).get("matches", []) if m.get("entity_id")]
    if not matches:
        return
    held = st.session_state.get("kyc_photo") or {}
    customer = held.get("bytes") if held.get("id") == record["id"] else None
    st.markdown("**Face match: customer photo and watchlist reference**")
    for m in matches:
        score = m.get("score", m.get("confidence"))
        threshold = m.get("threshold")
        try:
            reference = client.watchlist_photo(m["entity_id"])
        except ApiError:
            reference = None
        left, right = st.columns(2)
        if customer:
            left.image(customer, caption="Customer upload", width=220)
        else:
            left.info("Customer photo is not available in this session.")
        if reference:
            right.image(reference, caption=f"Watchlist reference {m['entity_id']} ({m.get('list_name', 'unknown')})", width=220)
        else:
            right.info("No reference photo available for this entry.")
        if score is not None and threshold is not None:
            st.caption(f"Similarity {float(score):.2f} (threshold {float(threshold):.2f}). Triage signal only; a human decides.")
        elif score is not None:
            st.caption(f"Confidence {float(score):.2f} (vision-model estimate, no threshold). Triage signal only; a human decides.")


def document_label(value: str) -> str:
    """'pan_card' -> 'PAN card'; other document types use the theme's readable labels."""
    return DOCUMENT_LABELS.get(value, theme.nice(value))


def onboarding_meta(client: ApiClient) -> dict | None:
    """Form metadata from ``GET /onboarding/meta``, fetched once per session. ``None`` means the API does
    not offer it (or returned something unexpected) and the form falls back to plain text fields."""
    if "kyc_meta" not in st.session_state:
        meta = None
        try:
            raw = client.onboarding_meta()
            countries = [(str(c["code"]).upper(), str(c["name"])) for c in raw["countries"]]
            rules = raw["doc_rules"]
            if countries and raw["document_types"] and isinstance(rules, dict):
                meta = {
                    "country_codes": [code for code, _ in countries],
                    "country_name": dict(countries),
                    "document_types": list(raw["document_types"]),
                    "doc_rules": rules,
                    "id_verification": list(raw.get("id_verification") or ID_VERIFICATION),
                    "kyc_statuses": list(raw.get("kyc_statuses") or KYC_STATUSES),
                }
        except (ApiError, httpx.HTTPError, KeyError, TypeError, ValueError, AttributeError):
            meta = None
        st.session_state["kyc_meta"] = meta
    return st.session_state["kyc_meta"]


def _country_label(meta: dict):
    names = meta["country_name"]
    return lambda code: f"{names.get(code, code)} ({code})" if code else "Select"


def _field_error(errors: dict[str, str], field: str) -> None:
    if reason := errors.get(field):
        st.error(reason)


def _date_text(value) -> str:
    if isinstance(value, date):
        return value.isoformat()
    return str(value or "").strip()


def _months_ago(today: date, months: int) -> date:
    year, month = divmod(today.year * 12 + today.month - 1 - months, 12)
    month += 1
    for day in range(today.day, 0, -1):  # clamp 31 March -> 28/29 February
        try:
            return date(year, month, day)
        except ValueError:
            continue
    return date(year, month, 1)


NAME_PUNCTUATION = frozenset(" .'-")
MOBILE_E164 = re.compile(r"^\+\d{8,15}$")
MOBILE_IN = re.compile(r"^\+91[6-9]\d{9}$")


def check_name(raw: str) -> str:
    """Mirror of the server's name rule. Returns a reason, or '' when the name looks fine."""
    name = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", raw or "")).strip()
    if not name:
        return "Full name is required."
    if any(ch.isdigit() for ch in name):
        return "Full name must not contain digits."
    if not 2 <= len(name) <= 100:
        return "Full name must be 2 to 100 characters."
    if any(not (ch.isalpha() or ch in NAME_PUNCTUATION) for ch in name):
        return "Full name may only contain letters, spaces, dots, apostrophes and hyphens."
    if re.search(r"[.'-]{2,}", name) or re.search(r"(.)\1{3,}", name):
        return "Full name has repeated punctuation or characters."
    return ""


def check_mobile(raw: str, country: str) -> str:
    """E.164 (+ country code, 8 to 15 digits); an Indian mobile is +91 then 10 digits starting 6 to 9."""
    mobile = re.sub(r"[\s\-()]", "", raw or "")
    if not mobile:
        return ""
    if not MOBILE_E164.match(mobile):
        return "Mobile number must be in international format: + country code, then 8 to 15 digits in total."
    if country.upper() == "IN" and not MOBILE_IN.match(mobile):
        return "An Indian mobile number is +91 followed by 10 digits starting with 6, 7, 8 or 9."
    return ""


def precheck_onboarding(fields: dict[str, str], rule: dict[str, str], today: date) -> dict[str, str]:
    """Client-side checks that mirror the server rules, so mistakes show before any API call.
    The server stays the authority. Returns {field: reason}; reasons never repeat the value typed."""
    errors: dict[str, str] = {}
    if reason := check_name(fields["full_name"]):
        errors["full_name"] = reason
    if reason := check_mobile(fields["mobile"], fields["country"]):
        errors["mobile"] = reason

    label = document_label(fields["document_type"])
    issuing, issuing_rule = fields["issuing_country"].upper(), rule.get("issuing_country", "optional")
    if issuing_rule == "IN" and issuing != "IN":
        errors["issuing_country"] = f"A {label} must be issued in India (IN)."
    elif issuing_rule == "required" and not issuing:
        errors["issuing_country"] = f"Select the issuing country of the {label}."

    expiry_text, expiry_rule = fields["document_expiry"], rule.get("expiry", "optional")
    expiry = None
    if expiry_text:
        try:
            expiry = date.fromisoformat(expiry_text)
        except ValueError:
            errors["document_expiry"] = "Document expiry must be a real date (YYYY-MM-DD)."
    if "document_expiry" in errors:
        return errors
    if expiry_rule == "none" and expiry is not None:
        errors["document_expiry"] = f"A {label} has no expiry date."
    elif expiry_rule == "required_future":
        if expiry is None:
            errors["document_expiry"] = f"Enter the expiry date of the {label}."
        elif expiry <= today:
            errors["document_expiry"] = f"The {label} has expired; the expiry date must be after today."
    elif expiry_rule == "recent_3m":
        if expiry is None:
            errors["document_expiry"] = "Enter the bill date."
        elif expiry > today:
            errors["document_expiry"] = "The bill date cannot be in the future."
        elif expiry < _months_ago(today, 3):
            errors["document_expiry"] = "The bill must be dated within the last 3 months."
    return errors


def check_photo(data: bytes) -> tuple[tuple[int, int] | None, str]:
    """(width, height) and a reason when the photo fails the size and shape checks, else ''.
    Blur, brightness and blank-image checks run on the server."""
    if not data:
        return None, "The photo is empty."
    if len(data) > PHOTO_MAX_BYTES:
        return None, "The photo is larger than 2 MB."
    try:
        with Image.open(io.BytesIO(data)) as img:
            fmt, size = img.format, img.size
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return None, "The photo could not be read as an image."
    if fmt not in ("PNG", "JPEG"):
        return size, "The photo must be a PNG or JPEG image."
    width, height = size
    if min(width, height) < PHOTO_MIN_SIDE:
        return size, f"The photo must be at least {PHOTO_MIN_SIDE} x {PHOTO_MIN_SIDE} pixels."
    if max(width, height) > 2 * min(width, height):
        return size, "The photo is too narrow or too wide (at most 2:1)."
    return size, ""


def _submit_onboarding(
    client: ApiClient, fields: dict[str, str], photo: tuple[str, bytes, str] | None, found: dict[str, str]
) -> None:
    """Send the intake unless the pre-checks failed. Results, field errors and a notice go to session state
    for the rerun that follows, so each error shows under its own field."""
    st.session_state["kyc_errors"], st.session_state["kyc_notice"] = {}, ""
    if found:
        st.session_state["kyc_errors"] = found
        st.session_state["kyc_notice"] = "Fix the fields marked above. Nothing was sent."
        return
    try:
        with st.spinner("Screening..."):
            st.session_state["kyc_last"] = client.onboarding_screen(fields, photo)
    except ApiError as exc:
        known = {k: v for k, v in exc.fields.items() if k in KYC_FORM_FIELDS}
        other = {k: v for k, v in exc.fields.items() if k not in KYC_FORM_FIELDS}
        st.session_state["kyc_errors"] = known
        if exc.fields:
            extra = "; ".join(f"{k}: {v}" for k, v in other.items())
            st.session_state["kyc_notice"] = f"Screening rejected ({exc.status}). Fix the fields marked above." + (
                f" {extra}" if extra else ""
            )
        else:
            st.session_state["kyc_notice"] = f"Screening rejected ({exc.status}): {exc.detail}"
    except httpx.HTTPError as exc:
        st.session_state["kyc_notice"] = f"Screening failed: {type(exc).__name__}"


KYC_FORM_FIELDS = frozenset(
    {
        "full_name", "mobile", "address", "country", "document_type", "issuing_country",
        "document_expiry", "kyc_status", "id_verification", "photo",
    }
)


KYC_REASON_MIN = 10
KYC_REASON_MAX = 500


def _decide(client: ApiClient, kyc_id: str, decision: str, reason: str = "") -> dict:
    try:
        return client.onboarding_decide(kyc_id, decision, reason)
    except ApiError as exc:
        st.error(exc.fields["reason"] if "reason" in exc.fields else f"{exc.status}: {exc.detail}")
        return st.session_state.kyc_last


def _render_kyc_decision(client: ApiClient, record: dict, officer: bool) -> None:
    """Decision area of an onboarding alert: the recorded decision and reason, or the officer's form
    (reason text, confirmation, then Clear or Escalate), or a waiting note for analysts. Nothing is
    ever decided automatically."""
    decision = record.get("decision")
    if decision:
        st.info(f"Decision: {decision['decision']} by {decision['by']}")
        if decision.get("reason"):
            st.markdown("**Officer reason**")
            st.text(decision["reason"])
        return
    if not record["result"]["alert"]:
        return
    if not officer:
        st.info("Awaiting officer decision")
        return
    kyc_id = record["id"]
    reason = st.text_area(
        f"Reason for the decision ({KYC_REASON_MIN} to {KYC_REASON_MAX} characters, no personal data)",
        key=f"kyc-reason-{kyc_id}",
        max_chars=KYC_REASON_MAX,
    )
    length = len(reason.strip())
    ready = KYC_REASON_MIN <= length <= KYC_REASON_MAX
    if length and not ready:
        st.caption(f"The reason needs at least {KYC_REASON_MIN} characters ({length} so far).")
    confirmed = st.checkbox(
        "I confirm this is my decision and the reason is accurate", key=f"kyc-confirm-{kyc_id}"
    )
    enabled = ready and confirmed
    col_a, col_b = st.columns(2)
    if col_a.button("Clear (officer)", key=f"kyc-clear-{kyc_id}", disabled=not enabled):
        st.session_state.kyc_last = _decide(client, kyc_id, "clear", reason.strip())
        if st.session_state.kyc_last.get("decision"):
            st.rerun()  # on an error the message stays on screen instead
    if col_b.button("Escalate (officer)", key=f"kyc-escalate-{kyc_id}", disabled=not enabled):
        st.session_state.kyc_last = _decide(client, kyc_id, "escalate", reason.strip())
        if st.session_state.kyc_last.get("decision"):
            st.rerun()  # on an error the message stays on screen instead


# ---------------------------------------------------------------- screened customers (list, open, reset)
PENDING_DECISIONS = ("pending", "clear", "escalate")
ALERT_FILTERS = {"All": None, "Alert": True, "No alert": False}


def _clear_kyc_state() -> None:
    """Drop every KYC widget key (``kyc-*``), the errors, the notice, the busy flag and the last result."""
    for key in [k for k in st.session_state.keys() if isinstance(k, str) and k.startswith("kyc-")]:
        del st.session_state[key]
    for key in ("kyc_last", "kyc_errors", "kyc_notice", "kyc_busy", "kyc_last_sig"):
        st.session_state.pop(key, None)


def _open_onboarding(client: ApiClient) -> None:
    """Selectbox callback: load the chosen record into the results view."""
    kyc_id = st.session_state.get("kyc-open")
    if not kyc_id:
        return
    try:
        st.session_state["kyc_last"] = client.onboarding_get(kyc_id)
        st.session_state["kyc_notice"] = ""
        st.session_state["kyc_errors"] = {}
        st.session_state.pop("kyc_last_sig", None)
    except ApiError as exc:
        st.session_state["kyc_notice"] = f"Could not open the record ({exc.status}): {exc.detail}"
    except httpx.HTTPError as exc:
        st.session_state["kyc_notice"] = f"Could not open the record: {type(exc).__name__}"


def _submit_onboarding_once(
    client: ApiClient, fields: dict[str, str], photo: tuple[str, bytes, str] | None, found: dict[str, str]
) -> None:
    """Double-submit guard around ``_submit_onboarding``: ignored while a screening is running, and an
    identical submission of the result already on screen is not sent again."""
    if st.session_state.get("kyc_busy"):
        return
    signature = (tuple(sorted(fields.items())), (photo[0], len(photo[1])) if photo else None)
    if not found and st.session_state.get("kyc_last") and st.session_state.get("kyc_last_sig") == signature:
        st.session_state["kyc_notice"] = "This customer was just screened. Use Screen another customer for a new one."
        return
    st.session_state["kyc_busy"] = True
    try:
        _submit_onboarding(client, fields, photo, found)
    finally:
        st.session_state["kyc_busy"] = False
    if not found and not st.session_state.get("kyc_notice"):
        st.session_state["kyc_last_sig"] = signature


def render_onboarding_list(client: ApiClient) -> None:
    """Screened customers: pending-review count, filters, a masked table, open one, and start a new one."""
    head, action = st.columns([3, 1])
    head.markdown("**Screened customers**")
    action.button("Screen another customer", key="kyc-new", on_click=_clear_kyc_state)
    f1, f2 = st.columns(2)
    alert_label = f1.selectbox("Alert filter", list(ALERT_FILTERS), key="kyc-filter-alert")
    decision = f2.selectbox(
        "Decision filter", ["All", *PENDING_DECISIONS], format_func=theme.nice, key="kyc-filter-decision"
    )
    try:
        listing = client.onboarding_list(
            alert=ALERT_FILTERS[alert_label], decision=None if decision == "All" else decision
        )
    except (ApiError, httpx.HTTPError):
        st.caption("The list of screened customers is unavailable right now.")
        return
    st.metric("Pending officer review", listing["pending_review"])
    items = listing["items"]
    if not items:
        st.caption("No screened customers match." if listing["total"] else "No customers screened yet in this session.")
        return
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "Screened": i["created"].replace("T", " ")[:19],
                    "Customer (masked)": i["customer"],
                    "Alert": "Yes" if i["alert"] else "No",
                    **{
                        ATTRIBUTE_LABELS.get(k, k): theme.nice(v) for k, v in i["attributes"].items()
                    },
                    "Decision": theme.nice(i["decision"]),
                }
                for i in items
            ]
        ),
        hide_index=True,
        width="stretch",
    )
    by_id = {i["id"]: i for i in items}
    st.selectbox(
        "Open a screened customer",
        list(by_id),
        index=None,
        placeholder="Choose a row to load its result",
        format_func=lambda k: f"{by_id[k]['created'].replace('T', ' ')[:19]} · {by_id[k]['customer']}"
        + (" · alert" if by_id[k]["alert"] else ""),
        key="kyc-open",
        on_change=_open_onboarding,
        args=(client,),
    )


main()  # Streamlit executes this file as a script on every interaction
