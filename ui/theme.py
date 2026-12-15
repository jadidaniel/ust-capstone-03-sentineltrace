"""Look and feel for the review screen: CSS, status pills and readable labels.

Safety: the only HTML this app renders is built here, from fixed tone names and
text passed through html.escape(). Model-written narratives never go through
these helpers; they are shown in text areas only (guardrail 19).
"""

from __future__ import annotations

import html

import streamlit as st

TONES = ("ok", "info", "warn", "danger", "neutral")

CSS = """
<style>
/* ---- page: light grey canvas, white cards ---- */
[data-testid="stAppViewContainer"] > .main, [data-testid="stApp"] { background: #F4F6F9; }
[data-testid="stHeader"] { background: transparent; }
.block-container { padding-top: 1.6rem; padding-bottom: 3rem; max-width: 1280px; }
#MainMenu, footer { visibility: hidden; }
h1, [data-testid="stHeading"] h1 { font-weight: 650 !important; font-size: 1.55rem !important; line-height: 1.3 !important;
  letter-spacing: -0.01em; margin: 0 !important; padding: 0 !important; color: #14213D !important; }
h2, h3, [data-testid="stHeading"] h2, [data-testid="stHeading"] h3 { font-weight: 600 !important;
  font-size: 1.1rem !important; letter-spacing: -0.005em; color: #14213D !important; }
.stButton > button p { white-space: normal; line-height: 1.25; }
.stButton > button { height: auto; min-height: 2.5rem; overflow-wrap: anywhere; }
h3 { font-size: 1.05rem; margin: 1.3rem 0 0.5rem 0; }
p, label, li { color: #2B3445; }
.page-sub { font-size: 0.9rem; color: #667085; margin: 0.15rem 0 1.1rem 0; }

/* ---- tabs ---- */
[data-baseweb="tab-list"] { gap: 0.1rem; border-bottom: 1px solid #DDE2EA; margin-bottom: 0.4rem; }
[data-baseweb="tab"] { height: 2.6rem; padding: 0 1rem; font-weight: 500; color: #667085; }
[aria-selected="true"][data-baseweb="tab"] { color: #14213D; font-weight: 600; }
[data-baseweb="tab-highlight"] { background-color: #1D4ED8 !important; height: 2px; }

/* ---- summary figures ---- */
[data-testid="stMetric"] { background: #FFFFFF; border: 1px solid #E3E7EE; border-left: 3px solid #1D4ED8;
  border-radius: 8px; padding: 0.85rem 1.1rem; box-shadow: 0 1px 2px rgba(20, 33, 61, 0.04); }
[data-testid="stMetricLabel"] p { color: #667085; font-size: 0.78rem; font-weight: 500; text-transform: uppercase;
  letter-spacing: 0.04em; white-space: normal; overflow: visible; }
[data-testid="stMetricLabel"] { overflow: visible; }
[data-testid="stMetricValue"] { font-weight: 650; color: #14213D; font-size: clamp(1.4rem, 2vw, 1.9rem); overflow: visible; }
[data-testid="stMetricValue"] > div { overflow: visible; text-overflow: clip; }

/* ---- cards, tables, forms ---- */
[data-testid="stVerticalBlockBorderWrapper"]:has(> div > [data-testid="stVerticalBlock"]) { border-radius: 10px; }
[data-testid="stForm"], div[data-testid="stVerticalBlockBorderWrapper"] { background: #FFFFFF; border-color: #E3E7EE; }
[data-testid="stDataFrame"] { background: #FFFFFF; border: 1px solid #E3E7EE; border-radius: 8px; overflow: hidden; }
[data-testid="stExpander"] { background: #FFFFFF; border: 1px solid #E3E7EE; border-radius: 8px; }
[data-testid="stExpander"] summary { font-weight: 500; }
[data-testid="stTextArea"] textarea { font-size: 0.92rem; line-height: 1.55; background: #FFFFFF; }
[data-testid="stAlert"] { border-radius: 8px; }
.stButton > button, .stDownloadButton > button, [data-testid="stFormSubmitButton"] > button {
  border-radius: 6px; font-weight: 500; padding: 0.45rem 1rem; }
button[kind="primary"], button[data-testid="stBaseButton-primary"], button[data-testid="stBaseButton-primaryFormSubmit"] {
  background: #1D4ED8 !important; border-color: #1D4ED8 !important; }
button[kind="primary"] *, button[data-testid="stBaseButton-primary"] *, button[data-testid="stBaseButton-primaryFormSubmit"] * {
  color: #FFFFFF !important; }
button[kind="primary"]:hover, button[data-testid="stBaseButton-primary"]:hover,
button[data-testid="stBaseButton-primaryFormSubmit"]:hover { background: #1E40AF !important; border-color: #1E40AF !important; }

/* ---- status badges ---- */
.pill { display: inline-block; padding: 0.16rem 0.65rem; border-radius: 999px; font-size: 0.75rem;
  font-weight: 600; line-height: 1.5; border: 1px solid transparent; white-space: nowrap; }
.pill-ok      { background: #E6F4EC; color: #17633F; border-color: #C3E3D0; }
.pill-info    { background: #E8EFFD; color: #1E40AF; border-color: #C9D8F7; }
.pill-warn    { background: #FFF3DC; color: #8A5A00; border-color: #F2DDAA; }
.pill-danger  { background: #FDEBEA; color: #A12A22; border-color: #F3C9C5; }
.pill-neutral { background: #EEF1F5; color: #475467; border-color: #DDE2EA; }

/* ---- sidebar: deep navy ---- */
[data-testid="stSidebar"] { background: #14213D; border-right: none; }
[data-testid="stSidebar"] * { color: #D6DEEC; }
[data-testid="stSidebar"] [data-testid="stSidebarContent"] { padding-top: 0.6rem; }
[data-testid="stSidebar"] .stButton > button { background: transparent; border: 1px solid #3B4A6B; color: #E6ECF7; }
[data-testid="stSidebar"] .stButton > button:hover { background: #1F3159; border-color: #5A6D96; color: #FFFFFF; }
[data-testid="stSidebar"] [data-testid="stExpander"] { background: transparent; border: 1px solid #2E3D60; }
[data-testid="stSidebar"] [data-testid="stExpander"] * { color: #C2CCE0; }
[data-testid="stSidebar"] hr { border-color: #2E3D60; }
.brand { margin: 0.3rem 0 1.4rem 0; }
.brand-name { font-weight: 700; font-size: 1.15rem; color: #FFFFFF !important; letter-spacing: 0.01em; }
.brand-sub { font-size: 0.74rem; color: #8FA0C2 !important; margin-top: 0.15rem; }
.user-card { display: flex; align-items: center; gap: 0.75rem; padding: 0.75rem 0.8rem; margin-bottom: 0.8rem;
  background: #1B2C50; border: 1px solid #2E3D60; border-radius: 10px; }
.avatar { flex: 0 0 2.4rem; height: 2.4rem; border-radius: 50%; display: grid; place-items: center;
  background: #3B5BDB; color: #FFFFFF !important; font-weight: 650; font-size: 0.9rem; }
.user-name { font-weight: 600; color: #FFFFFF !important; font-size: 0.95rem; line-height: 1.2; }
.user-role { font-size: 0.76rem; color: #9DB0D6 !important; margin-top: 0.1rem; }
.side-note { font-size: 0.74rem; color: #8FA0C2 !important; line-height: 1.5; margin-top: 1.2rem; }

/* ---- sign-in page ---- */
.login-wordmark { text-align: center; margin: 3.5rem 0 1.2rem 0; }
.login-wordmark .name { font-size: 1.5rem; font-weight: 700; color: #14213D; letter-spacing: 0.01em; }
.login-wordmark .sub { font-size: 0.88rem; color: #667085; margin-top: 0.2rem; }
.login-card-title h1 { text-align: center; font-size: 1.15rem !important; }
.login-note { text-align: center; font-size: 0.78rem; color: #8A94A6; margin-top: 0.8rem; }

/* ---- case header and progress ---- */
.case-title { font-size: 1rem; font-weight: 600; color: #14213D; margin: 0.1rem 0; }
.case-meta { font-size: 0.82rem; color: #667085; }
.stepper { display: flex; gap: 0.5rem; margin: 0.6rem 0 1rem 0; }
.step { flex: 1; font-size: 0.78rem; font-weight: 500; color: #98A2B3; border-top: 3px solid #E3E7EE; padding-top: 0.4rem; }
.step-done { color: #17633F; border-top-color: #2E9E6B; }
.step-current { color: #1D4ED8; font-weight: 650; border-top-color: #1D4ED8; }
.step-todo { color: #98A2B3; }
.step-stopped { color: #A12A22; border-top-color: #D9534A; }

/* ---- focus rings (never remove an outline without a replacement) ---- */
button:focus-visible, a:focus-visible, input:focus-visible, textarea:focus-visible, select:focus-visible,
[role="radio"]:focus-visible, [data-baseweb="select"]:focus-within, summary:focus-visible,
[data-testid="stCheckbox"] input:focus-visible + div, [data-testid="stRadio"] label:focus-within {
  outline: 2px solid #1D4ED8; outline-offset: 2px; }
[data-testid="stSidebar"] button:focus-visible, [data-testid="stSidebar"] a:focus-visible,
[data-testid="stSidebar"] summary:focus-visible, [data-testid="stSidebar"] [data-testid="stRadio"] label:focus-within {
  outline: 2px solid #9DB4FF; outline-offset: 2px; }
input, textarea, [data-baseweb="select"] > div, [data-baseweb="input"] { border-color: #8A94A6; }

/* ---- sidebar navigation: radio styled as a list with a left bar ---- */
[data-testid="stSidebar"] [data-testid="stRadio"] [role="radiogroup"] { gap: 0.15rem; }
[data-testid="stSidebar"] [data-testid="stRadio"] label { padding: 0.5rem 0.75rem; border-left: 3px solid transparent;
  border-radius: 0 6px 6px 0; width: 100%; cursor: pointer; transition: background-color 120ms, border-color 120ms; }
[data-testid="stSidebar"] [data-testid="stRadio"] label > div:first-child { display: none; }
[data-testid="stSidebar"] [data-testid="stRadio"] label:hover { background: #1B2C50; }
[data-testid="stSidebar"] [data-testid="stRadio"] label:has(input:checked) { background: #1B2C50;
  border-left-color: #9DB4FF; font-weight: 600; }
[data-testid="stSidebar"] [data-testid="stRadio"] label:has(input:checked) * { color: #FFFFFF; font-weight: 600; }
.stButton > button, .stDownloadButton > button { transition: background-color 120ms, border-color 120ms, color 120ms; }

/* ---- callout, empty state, section label, key-values, case header, working notice ---- */
.callout { border: 1px solid transparent; border-left-width: 4px; border-radius: 10px; padding: 0.75rem 1rem; margin: 0.4rem 0 0.8rem 0; }
.callout-title { font-weight: 600; font-size: 0.9375rem; line-height: 1.3; }
.callout-body { font-size: 0.8125rem; line-height: 1.5; margin-top: 0.15rem; }
.callout-ok      { background: #E6F4EC; color: #17633F; border-color: #17633F; }
.callout-info    { background: #E8EFFD; color: #1E40AF; border-color: #1E40AF; }
.callout-warn    { background: #FFF3DC; color: #8A5A00; border-color: #8A5A00; }
.callout-danger  { background: #FDEBEA; color: #A12A22; border-color: #A12A22; }
.callout-neutral { background: #EEF1F5; color: #475467; border-color: #475467; }
.empty { border: 1px dashed #8A94A6; border-radius: 10px; background: #FFFFFF; padding: 1.5rem 1rem; text-align: center; margin: 0.6rem 0; }
.empty-title { font-weight: 600; font-size: 1.0625rem; color: #14213D; line-height: 1.3; }
.empty-body { font-size: 0.8125rem; color: #667085; margin-top: 0.25rem; line-height: 1.5; }
.section-label { font-size: 0.75rem; font-weight: 600; text-transform: uppercase; letter-spacing: 0.06em; color: #667085; margin: 1rem 0 0.4rem 0; }
.kv { display: flex; flex-wrap: wrap; gap: 0.25rem 1.5rem; margin: 0.4rem 0 0 0; }
.kv > div { display: flex; gap: 0.4rem; align-items: baseline; }
.kv-k { font-size: 0.75rem; color: #667085; font-weight: 500; }
.kv-v { font-size: 0.8125rem; color: #1F2937; margin: 0; }
.case-head { background: #FFFFFF; border: 1px solid #DDE2EA; border-radius: 10px; padding: 0.9rem 1.1rem; margin: 0.4rem 0 0.6rem 0; }
.case-pills { display: flex; flex-wrap: wrap; gap: 0.4rem; margin-top: 0.4rem; }
.working { background: #E8EFFD; color: #1E40AF; border: 1px solid #C9D8F7; border-radius: 10px; padding: 0.75rem 1rem;
  font-size: 0.9375rem; line-height: 1.5; margin: 0.4rem 0; }
.alert-banner { display: flex; gap: 0.75rem; align-items: flex-start; background: #B42318; color: #FFFFFF; border-radius: 10px;
  padding: 0.9rem 1.1rem; margin: 0.4rem 0 0.8rem 0; box-shadow: 0 0 0 3px #FDEBEA; }
.alert-banner .alert-icon { font-size: 1.4rem; line-height: 1.1; }
.alert-banner .alert-title { font-weight: 700; font-size: 1rem; letter-spacing: 0.02em; text-transform: uppercase; }
.alert-banner .alert-body { font-size: 0.875rem; line-height: 1.5; margin-top: 0.1rem; }
.alert-banner *, .alert-banner { color: #FFFFFF; }
.attr-card { background: #FFFFFF; border: 1px solid #E3E7EE; border-left: 4px solid #17633F; border-radius: 10px; padding: 0.75rem 1rem; height: 100%; }
.attr-card.attr-alert { border-color: #F3C9C5; border-left-color: #B42318; background: #FFF8F7; }
.attr-title { font-weight: 650; font-size: 0.95rem; color: #14213D; margin-bottom: 0.35rem; }
.attr-line { font-size: 0.8125rem; color: #475467; line-height: 1.5; margin-top: 0.3rem; overflow-wrap: anywhere; }
[class*="st-key-kyc-escalate"] button { background: #B42318 !important; border-color: #B42318 !important; color: #FFFFFF !important; }
[class*="st-key-kyc-escalate"] button:hover { background: #912018 !important; border-color: #912018 !important; }
.cust-card { background: #FFFFFF; border: 1px solid #E3E7EE; border-radius: 10px; padding: 0.8rem 1.1rem; }
.cust-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(14rem, 1fr)); gap: 0.7rem 1.5rem; margin: 0; }
.cust-grid dt { font-size: 0.72rem; color: #667085; text-transform: uppercase; letter-spacing: 0.05em; font-weight: 600; }
.cust-grid dd { margin: 0.1rem 0 0 0; font-size: 0.9rem; color: #14213D; overflow-wrap: anywhere; }

/* ---- responsive ---- */
[data-testid="stMetric"] { min-width: 10rem; }
@media (max-width: 900px) {
  [data-testid="stHorizontalBlock"]:has([data-testid="stMetric"]) { flex-wrap: wrap; }
  [data-testid="stHorizontalBlock"]:has([data-testid="stMetric"]) > [data-testid="stColumn"] { flex: 1 1 45%; min-width: 10rem; }
  .stepper { flex-wrap: wrap; }
}
@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after { transition: none !important; animation: none !important; }
}
</style>
"""


def inject() -> None:
    st.markdown(CSS, unsafe_allow_html=True)


def pill(text: str, tone: str = "neutral", icon: str = "") -> str:
    """HTML for one status pill. Text is escaped; tone must be one of TONES."""
    if tone not in TONES:
        tone = "neutral"
    label = html.escape(text)
    return f'<span class="pill pill-{tone}">{(html.escape(icon) + " ") if icon else ""}{label}</span>'


def show_pills(*pills: str) -> None:
    st.markdown("".join(pills), unsafe_allow_html=True)


def subtitle(text: str) -> str:
    """HTML for the page subtitle. Text is escaped."""
    return f'<p class="page-sub">{html.escape(text)}</p>'


def show_subtitle(text: str) -> None:
    st.markdown(subtitle(text), unsafe_allow_html=True)


STEP_LABELS = ("Drafted", "Officer review", "Approved", "Filed")
STEP_STATES = ("done", "current", "todo", "stopped")
_STEP_MARK = {"done": "\u2713 ", "current": "\u25cf ", "todo": "", "stopped": "\u2715 "}


def case_step_states(status: str | None) -> list[tuple[str, str]]:
    """(label, state) per step for a case status. A rejected case stops at 'Rejected'."""
    if status == "filed":
        states = ["done", "done", "done", "done"]
    elif status == "approved":
        states = ["done", "done", "done", "current"]
    elif status == "rejected":
        states = ["done", "done", "stopped", "todo"]
    elif status == "pending_officer_approval":
        states = ["done", "current", "todo", "todo"]
    else:
        states = ["current", "todo", "todo", "todo"]
    labels = list(STEP_LABELS)
    if status == "rejected":
        labels[2] = "Rejected"
    return list(zip(labels, states))


def stepper(status: str | None) -> str:
    """HTML for the case progress stepper. Only fixed class names; labels are escaped."""
    items = "".join(
        f'<span class="step step-{state}">{html.escape(_STEP_MARK[state] + label)}</span>'
        for label, state in case_step_states(status)
    )
    return f'<div class="stepper">{items}</div>'


def show_stepper(status: str | None) -> None:
    st.markdown(stepper(status), unsafe_allow_html=True)


def brand() -> None:
    st.markdown(
        '<div class="brand"><div class="brand-name">SentinelTrace</div>'
        '<div class="brand-sub">AML and KYC investigations</div></div>',
        unsafe_allow_html=True,
    )


def initials(name: str) -> str:
    parts = [w for w in name.replace("-", " ").split() if w]
    return "".join(w[0] for w in parts[:2]).upper() or "?"


def user_card(name: str, role_text: str, user_id: str) -> str:
    """Sidebar user card. All text is escaped."""
    return (
        f'<div class="user-card"><div class="avatar">{html.escape(initials(name))}</div><div>'
        f'<div class="user-name">{html.escape(name)}</div>'
        f'<div class="user-role">{html.escape(role_text)} \u00b7 {html.escape(user_id)}</div></div></div>'
    )


def show_user_card(name: str, role_text: str, user_id: str) -> None:
    st.markdown(user_card(name, role_text, user_id), unsafe_allow_html=True)


def show_side_note(text: str) -> None:
    st.markdown(f'<div class="side-note">{html.escape(text)}</div>', unsafe_allow_html=True)


def login_wordmark() -> str:
    return (
        '<div class="login-wordmark"><div class="name">SentinelTrace</div>'
        '<div class="sub">AML and KYC investigations</div></div>'
    )


def hide_sidebar() -> None:
    st.markdown(
        '<style>[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"] { display: none; }</style>',
        unsafe_allow_html=True,
    )


def case_heading(case_id: str, account_id: str) -> str:
    return f'<div class="case-title">Case {html.escape(case_id)} \u00b7 account {html.escape(account_id)}</div>'


SEVERITY_STYLE = {
    "High": "background-color: #FDEBEA; color: #A12A22; font-weight: 600",
    "Medium": "background-color: #FFF3DC; color: #8A5A00; font-weight: 600",
    "Low": "background-color: #E8EFFD; color: #1E40AF; font-weight: 600",
}


def severity_cell(value: str) -> str:
    return SEVERITY_STYLE.get(value, "")


# --------------------------------------------------------------------------- readable labels
ACRONYMS = frozenset({"ach", "atm", "pos", "pep", "sar", "kyc", "aml", "txn", "id"})


def nice(value: str) -> str:
    """'card_data_exposure' -> 'Card data exposure'; 'ach_in' -> 'ACH in'."""
    words = [w.upper() if w.lower() in ACRONYMS else w for w in value.replace("_", " ").split()]
    text = " ".join(words)
    return text[:1].upper() + text[1:]


ROLE_LABEL = {"investigator": "Investigator", "compliance_officer": "Compliance Officer"}

STATUS_LABEL = {
    None: "No draft yet",
    "pending_officer_approval": "Awaiting officer review",
    "approved": "Approved",
    "rejected": "Rejected",
    "filed": "Filed",
}
STATUS_TONE = {
    None: "neutral",
    "pending_officer_approval": "warn",
    "approved": "ok",
    "rejected": "danger",
    "filed": "info",
}

ACTION_LABEL = {
    "view_case": "Viewed case",
    "investigate": "Ran investigation",
    "decision_approve": "Approved",
    "decision_edit": "Edited and approved",
    "decision_reject": "Rejected",
    "file": "Filed",
    "file_denied": "Filing denied",
}

SEVERITY_TONE = {"high": "danger", "medium": "warn", "low": "info"}


# --------------------------------------------------------------------------- revamp components
SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}

STATUS_STYLE = {
    "No draft yet": "background-color: #EEF1F5; color: #475467; font-weight: 600",
    "Awaiting officer review": "background-color: #FFF3DC; color: #8A5A00; font-weight: 600",
    "Approved": "background-color: #E6F4EC; color: #17633F; font-weight: 600",
    "Rejected": "background-color: #FDEBEA; color: #A12A22; font-weight: 600",
    "Filed": "background-color: #E8EFFD; color: #1E40AF; font-weight: 600",
}


def inject_login() -> None:
    """CSS for the sign-in page (centred headings). Replaces any inline style in the app."""
    st.markdown(
        "<style>"
        '[data-testid="stHeading"] h1, h1 { text-align: center; }'
        ".login-wordmark, .login-note, .login-title { text-align: center; }"
        "</style>",
        unsafe_allow_html=True,
    )


def severity_pill(severity: str) -> str:
    return pill(nice(severity), SEVERITY_TONE.get((severity or "").lower(), "neutral"))


def status_pill(status: str | None, filed: bool = False) -> str:
    if filed:
        status = "filed"
    return pill(STATUS_LABEL.get(status, STATUS_LABEL[None]), STATUS_TONE.get(status, "neutral"))


def status_cell(value: str) -> str:
    return STATUS_STYLE.get(value, "")


def callout(tone: str, title: str, body: str = "") -> str:
    if tone not in TONES:
        tone = "neutral"
    text = f'<div class="callout-title">{html.escape(title)}</div>'
    if body:
        text += f'<div class="callout-body">{html.escape(body)}</div>'
    return f'<div class="callout callout-{tone}">{text}</div>'


def show_callout(tone: str, title: str, body: str = "") -> None:
    st.markdown(callout(tone, title, body), unsafe_allow_html=True)


def empty_state(title: str, body: str = "") -> str:
    text = f'<div class="empty-title">{html.escape(title)}</div>'
    if body:
        text += f'<div class="empty-body">{html.escape(body)}</div>'
    return f'<div class="empty">{text}</div>'


def show_empty_state(title: str, body: str = "") -> None:
    st.markdown(empty_state(title, body), unsafe_allow_html=True)


def section_label(text: str) -> str:
    return f'<div class="section-label">{html.escape(text)}</div>'


def show_section_label(text: str) -> None:
    st.markdown(section_label(text), unsafe_allow_html=True)


def kv_list(pairs: list[tuple[str, str]]) -> str:
    items = "".join(
        f'<div><dt class="kv-k">{html.escape(str(k))}</dt><dd class="kv-v">{html.escape(str(v))}</dd></div>'
        for k, v in pairs
    )
    return f'<dl class="kv">{items}</dl>'


def case_summary(
    case_id: str,
    account_id: str,
    status_html: str,
    severity_html: str,
    meta: list[tuple[str, str]],
) -> str:
    """Case header. status_html and severity_html must come from status_pill/severity_pill."""
    return (
        '<div class="case-head">'
        f"{case_heading(case_id, account_id)}"
        f'<div class="case-pills">{status_html}{severity_html}</div>'
        f"{kv_list(meta)}"
        "</div>"
    )


def show_case_summary(
    case_id: str,
    account_id: str,
    status_html: str,
    severity_html: str,
    meta: list[tuple[str, str]],
) -> None:
    st.markdown(case_summary(case_id, account_id, status_html, severity_html, meta), unsafe_allow_html=True)


def alert_banner(title: str, body: str = "") -> str:
    """High-visibility red banner for a screening alert. Text is escaped."""
    text = f'<div class="alert-title">{html.escape(title)}</div>'
    if body:
        text += f'<div class="alert-body">{html.escape(body)}</div>'
    return f'<div class="alert-banner" role="alert"><span class="alert-icon" aria-hidden="true">⚠</span><div>{text}</div></div>'


def show_alert_banner(title: str, body: str = "") -> None:
    st.markdown(alert_banner(title, body), unsafe_allow_html=True)


def attribute_card(title: str, status: str, alert: bool, lines: list[str]) -> str:
    """One screened attribute: red edge and an Alert pill when it raised an alert, green edge when clear."""
    pill_html = pill("Alert", "danger", "⚠") if alert else pill("Clear", "ok")
    body = "".join(f'<div class="attr-line">{html.escape(line)}</div>' for line in lines if line)
    return (
        f'<div class="attr-card{" attr-alert" if alert else ""}">'
        f'<div class="attr-title">{html.escape(title)}</div>'
        f'{pill_html} <span class="attr-line">{html.escape(status)}</span>{body}</div>'
    )


def show_attribute_card(title: str, status: str, alert: bool, lines: list[str]) -> None:
    st.markdown(attribute_card(title, status, alert, lines), unsafe_allow_html=True)


def detail_card(pairs: list[tuple[str, str]]) -> str:
    """Label and value grid for a record (instead of raw JSON). Values are escaped; blanks show a dash."""
    items = "".join(
        f"<div><dt>{html.escape(str(k))}</dt><dd>{html.escape(str(v) if v not in (None, '') else chr(8212))}</dd></div>"
        for k, v in pairs
    )
    return f'<div class="cust-card"><dl class="cust-grid">{items}</dl></div>'


def show_detail_card(pairs: list[tuple[str, str]]) -> None:
    st.markdown(detail_card(pairs), unsafe_allow_html=True)


def working_notice(text: str) -> str:
    return f'<div class="working" role="status">{html.escape(text)}</div>'


def show_working(text: str, container=None) -> None:
    (container if container is not None else st).markdown(working_notice(text), unsafe_allow_html=True)


def sort_findings(findings: list[dict]) -> list[dict]:
    """High, medium, low, then account id."""
    return sorted(
        findings,
        key=lambda f: (
            SEVERITY_ORDER.get(str(f.get("severity", "")).lower(), len(SEVERITY_ORDER)),
            str(f.get("account_id", "")),
        ),
    )
