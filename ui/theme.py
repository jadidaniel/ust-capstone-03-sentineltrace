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
.block-container { padding-top: 2.2rem; padding-bottom: 3rem; max-width: 1280px; }
h1 { font-weight: 750; letter-spacing: -0.02em; margin-bottom: 0.2rem; }
h2, h3 { font-weight: 650; letter-spacing: -0.01em; }
h3 { margin-top: 1.4rem; }

/* summary cards and containers */
[data-testid="stMetric"] {
  background: #FFFFFF; border: 1px solid #D9E2E6; border-radius: 14px;
  padding: 0.9rem 1.1rem; box-shadow: 0 1px 2px rgba(16, 42, 54, 0.04);
}
[data-testid="stMetricLabel"] p { color: #5B6F7B; font-size: 0.78rem; font-weight: 600;
  text-transform: uppercase; letter-spacing: 0.04em; white-space: normal; overflow: visible; }
[data-testid="stMetricLabel"] { overflow: visible; }
[data-testid="stMetricValue"] { font-weight: 750; letter-spacing: -0.02em;
  font-size: clamp(1.35rem, 2.1vw, 2rem); overflow: visible; }
[data-testid="stMetricValue"] > div { overflow: visible; text-overflow: clip; }
[data-testid="stDataFrame"] { border: 1px solid #D9E2E6; border-radius: 12px; overflow: hidden; }
[data-testid="stTextArea"] textarea { font-size: 0.95rem; line-height: 1.5; }
.stButton > button, .stDownloadButton > button { border-radius: 10px; font-weight: 600; }

/* status pills */
.pill { display: inline-flex; align-items: center; gap: 0.35rem; padding: 0.22rem 0.8rem;
  border-radius: 999px; font-size: 0.8rem; font-weight: 650; line-height: 1.5;
  border: 1px solid transparent; margin: 0 0.4rem 0.4rem 0; white-space: nowrap; }
.pill-ok      { background: #E4F6EC; color: #0B6B45; border-color: #BFE6D1; }
.pill-info    { background: #E3F1FA; color: #0B5A86; border-color: #BCDDF0; }
.pill-warn    { background: #FFF1D6; color: #8A5300; border-color: #F3D79A; }
.pill-danger  { background: #FDE5E5; color: #A11D1D; border-color: #F4BFBF; }
.pill-neutral { background: #EDF1F3; color: #43555F; border-color: #D9E2E6; }

/* sidebar brand */
.brand { display: flex; align-items: center; gap: 0.7rem; margin: 0.2rem 0 1.2rem 0; }
.brand-mark { width: 2.4rem; height: 2.4rem; border-radius: 0.7rem; display: grid; place-items: center;
  background: linear-gradient(135deg, #14B8A6, #0F766E); font-size: 1.3rem; }
.brand-name { font-weight: 750; font-size: 1.1rem; letter-spacing: -0.01em; line-height: 1.1; }
.brand-sub { font-size: 0.74rem; opacity: 0.75; }
[data-testid="stSidebar"] h2, [data-testid="stSidebar"] h3 { font-size: 0.78rem; text-transform: uppercase;
  letter-spacing: 0.08em; opacity: 0.7; font-weight: 700; margin-top: 1.1rem; }

/* page subtitle */
.page-sub { font-size: 1rem; color: #5B6F7B; margin: 0 0 0.8rem 0; }

/* case stepper */
.stepper { display: flex; flex-wrap: wrap; gap: 0.4rem; margin: 0.2rem 0 0.8rem 0; }
.step { padding: 0.2rem 0.75rem; border-radius: 999px; font-size: 0.78rem; font-weight: 650;
  border: 1px solid #D9E2E6; background: #EDF1F3; color: #6B7C86; }
.step-done { background: #E4F6EC; color: #0B6B45; border-color: #BFE6D1; }
.step-current { background: #E3F1FA; color: #0B5A86; border-color: #7FB8DA; box-shadow: 0 0 0 2px #E3F1FA; }
.step-todo { background: #F6F8F9; color: #8A99A2; }
.step-stopped { background: #FDE5E5; color: #A11D1D; border-color: #F4BFBF; }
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
        '<div class="brand"><div class="brand-mark">🛡️</div><div>'
        '<div class="brand-name">SentinelTrace</div>'
        '<div class="brand-sub">AML · KYC investigation copilot</div></div></div>',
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
    "pending_officer_approval": "Awaiting officer",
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

LAYER_LABEL = {
    "L1": "L1 Gateway",
    "L2": "L2 Input",
    "L3": "L3 Retrieval",
    "L4": "L4 Model",
    "L5": "L5 Agents",
    "L6": "L6 Output",
    "L7": "L7 Audit",
}
