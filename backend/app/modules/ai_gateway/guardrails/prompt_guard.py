# ruff: noqa: E501  (prototype style; see README)
"""Llama Prompt Guard 2 (22M) prompt-injection classifier, an extra signal for control P05.

A ``transformers`` text-classification pipeline runs on CPU inside the service, loaded lazily and
thread-safely from ``PROMPT_GUARD_DIR`` (default ``models/prompt-guard-2-22m``). Fetch the gated weights once
with ``scripts/fetch_guardrail_models.py``; nothing is downloaded at runtime.

``score(text)`` returns the malicious probability in [0, 1]. ``threshold()`` reads ``PROMPT_GUARD_THRESHOLD``
(default 0.8, uncalibrated; invalid values fall back to the default). If transformers/torch or the model is
missing, ``available()`` is False and P05 keeps running its regex rules only. The input text is never logged
and never put into an exception message.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

THRESHOLD_DEFAULT = 0.8  # uncalibrated; tune on labelled AML prompts before relying on it
MODEL_DIR_DEFAULT = "models/prompt-guard-2-22m"
_MALICIOUS_LABELS = {"label_1", "malicious", "injection", "jailbreak"}
_MAX_CHARS = 8000  # the model reads 512 tokens; bound the work on huge inputs

# A classifier maps text to a malicious score in [0, 1].
Classifier = Callable[[str], float]

_lock = threading.Lock()
_classifier: Classifier | None = None
_load_failed = False


def model_dir() -> Path:
    return Path(os.getenv("PROMPT_GUARD_DIR") or MODEL_DIR_DEFAULT)


def threshold() -> float:
    raw = os.getenv("PROMPT_GUARD_THRESHOLD")
    if raw is None or not raw.strip():
        return THRESHOLD_DEFAULT
    try:
        value = float(raw)
    except ValueError:
        return THRESHOLD_DEFAULT
    return value if 0.0 <= value <= 1.0 else THRESHOLD_DEFAULT


def set_classifier(fn: Classifier | None) -> None:
    """Inject a classifier (tests) or reset to lazy loading with ``None``."""
    global _classifier, _load_failed
    with _lock:
        _classifier = fn
        _load_failed = False


def _build_pipeline(path: Path) -> Classifier:
    from transformers import pipeline  # optional dependency, imported lazily

    pipe: Any = pipeline("text-classification", model=str(path), device=-1, top_k=None)

    def run(text: str) -> float:
        out = pipe(text[:_MAX_CHARS], truncation=True, max_length=512)
        rows = out[0] if out and isinstance(out[0], list) else out
        return max(
            (float(r["score"]) for r in rows if str(r["label"]).lower() in _MALICIOUS_LABELS),
            default=0.0,
        )

    return run


def _load() -> Classifier | None:
    global _classifier, _load_failed
    with _lock:
        if _classifier is not None:
            return _classifier
        if _load_failed:
            return None
        path = model_dir()
        if not (path / "config.json").is_file():
            _load_failed = True
            return None
        try:
            _classifier = _build_pipeline(path)
        except Exception:  # ImportError, corrupt weights, etc.: fall back to regex only
            _load_failed = True
            return None
        return _classifier


def available() -> bool:
    return _load() is not None


def score(text: str) -> float:
    """Malicious score in [0, 1]. Returns 0.0 when the classifier is unavailable or errors."""
    clf = _load()
    if clf is None or not text:
        return 0.0
    try:
        return float(clf(text))
    except Exception:
        return 0.0
