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
.block-container { padding-top: 2rem; padding-bottom: 3rem; max-width: 1240px; }
h1 { font-weight: 600; font-size: 1.65rem; letter-spacing: 0; margin-bottom: 0.15rem; color: #111827; }
h2, h3 { font-weight: 600; letter-spacing: 0; color: #111827; }
h3 { font-size: 1.1rem; margin-top: 1.2rem; }
#MainMenu, footer { visibility: hidden; }

/* summary figures: flat, hairline border, no shadow */
[data-testid="stMetric"] { background: #FFFFFF; border: 1px solid #E5E7EB; border-radius: 6px; padding: 0.75rem 1rem; }
[data-testid="stMetricLabel"] p { color: #6B7280; font-size: 0.78rem; font-weight: 500; white-space: normal; overflow: visible; }
[data-testid="stMetricLabel"] { overflow: visible; }
[data-testid="stMetricValue"] { font-weight: 600; font-size: clamp(1.3rem, 2vw, 1.8rem); overflow: visible; }
[data-testid="stMetricValue"] > div { overflow: visible; text-overflow: clip; }
[data-testid="stDataFrame"] { border: 1px solid #E5E7EB; border-radius: 6px; overflow: hidden; }
[data-testid="stTextArea"] textarea { font-size: 0.92rem; line-height: 1.55; }
.stButton > button, .stDownloadButton > button, [data-testid="stFormSubmitButton"] > button {
  border-radius: 5px; font-weight: 500; }
[data-testid="stForm"], [data-testid="stVerticalBlockBorderWrapper"] { border-color: #E5E7EB; border-radius: 6px; }
[data-baseweb="tab-list"] { gap: 0.25rem; border-bottom: 1px solid #E5E7EB; }
[data-baseweb="tab"] { font-weight: 500; }

/* labels (kept as small neutral tags, not coloured pills) */
.pill { display: inline-block; padding: 0.1rem 0.55rem; border-radius: 4px; font-size: 0.78rem;
  font-weight: 500; line-height: 1.5; border: 1px solid #D1D5DB; margin: 0 0.4rem 0.4rem 0; white-space: nowrap; }
.pill-ok      { background: #F0F7F2; color: #1F5D3A; border-color: #C9DFD0; }
.pill-info    { background: #F3F4F6; color: #374151; border-color: #D1D5DB; }
.pill-warn    { background: #FBF5E8; color: #7A5410; border-color: #E8D9B5; }
.pill-danger  { background: #FBEFEF; color: #8F2A2A; border-color: #EBCACA; }
.pill-neutral { background: #F3F4F6; color: #4B5563; border-color: #E5E7EB; }

/* sidebar wordmark */
.brand { margin: 0.2rem 0 1.1rem 0; padding-bottom: 0.9rem; border-bottom: 1px solid #E5E7EB; }
.brand-name { font-weight: 700; font-size: 1.05rem; color: #1F3A5F; line-height: 1.2; }
.brand-sub { font-size: 0.74rem; color: #6B7280; margin-top: 0.1rem; }

/* page subtitle */
.page-sub { font-size: 0.95rem; color: #6B7280; margin: 0 0 0.6rem 0; }

/* case progress: plain text steps */
.stepper { display: flex; flex-wrap: wrap; gap: 0.3rem 1.1rem; margin: 0.2rem 0 0.8rem 0;
  padding-bottom: 0.6rem; border-bottom: 1px solid #F3F4F6; }
.step { font-size: 0.82rem; font-weight: 500; color: #9CA3AF; }
.step-done { color: #1F5D3A; }
.step-current { color: #1F3A5F; font-weight: 700; }
.step-todo { color: #9CA3AF; }
.step-stopped { color: #8F2A2A; }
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
