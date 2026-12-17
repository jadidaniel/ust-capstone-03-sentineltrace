"""Prompt registry for the sar module (FR-AI-03). The version is stored on every draft."""

from typing import Final

PROMPT_ID: Final[str] = "sar_5ws_draft"
PROMPT_VERSION: Final[str] = "2026-12-17.2"
NARRATIVE_MAX_TOKENS: Final[int] = 2000

PROMPT_TEMPLATE: Final[str] = (
    "Draft a SAR narrative in exactly five labelled parts, in this order, each starting "
    "on its own line with its label and a colon: Who: / What: / When: / Where: / Why: . "
    "Write all five parts; keep each to two or three sentences so the whole narrative stays short. "
    "Use only the transactions and findings in the documents. Cite every fact with its txn_id, "
    "for example T001. Write dates exactly as they appear in the documents. "
    "Do not include card numbers or personal identifiers."
)

RETRY_SUFFIX: Final[str] = (
    " Your previous draft was missing these labelled parts: {missing}. "
    "Rewrite the whole narrative with all five parts, each on its own line starting with "
    "its label and a colon."
)

# Added only when guidance passages are supplied (FR-RAG-04). The grounding gate is unchanged.
GUIDANCE_SUFFIX: Final[str] = (
    " The document named guidance holds public reference wording about typologies. Use it only "
    "for terminology and regulator expectations, mainly in the Why part. Never take a "
    "transaction ID, amount, date or name from it; those come only from the transactions "
    "and findings documents."
)
