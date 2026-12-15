"""OpenTelemetry audit spans for every tool call and model call (FR-09, guardrail #24).

Each span carries the case ID and actor. Attributes are limited to identifiers, counts and
provider/model names: never prompt text, narratives, or customer data. On error only the
exception class name is recorded, because messages can echo sensitive input.

Without ``configure_tracing`` the spans go to OpenTelemetry's global provider, which is a
no-op unless the host application installed one. Call ``configure_tracing`` with any
SpanExporter (OTLP, console, in-memory for tests) to collect them.
"""

from __future__ import annotations

import logging
import os
import threading
from collections import OrderedDict
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Mapping

from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode

TRACER_NAME = "sentineltrace"
DEFAULT_SPAN_FILE = "logs/audit_spans.jsonl"
log = logging.getLogger(__name__)
_provider: Any | None = None  # set by configure_tracing; None means use the global provider
_span_file: Any | None = None  # handle opened by configure_from_env


# In-process trail per case for ``GET /cases/{id}/audit``. Holds only action, actor, timestamp and
# status (never attributes, prompts or narratives); bounded so it cannot grow without limit.
MAX_TRAIL_CASES = 5000
MAX_TRAIL_EVENTS = 200
_trail: "OrderedDict[str, list[dict[str, str]]]" = OrderedDict()
_trail_lock = threading.Lock()


def _record(case_id: str, action: str, actor: str, timestamp: str, status: str) -> None:
    with _trail_lock:
        events = _trail.setdefault(case_id, [])
        _trail.move_to_end(case_id)
        events.append({"action": action, "actor_id": actor, "timestamp": timestamp, "status": status})
        del events[:-MAX_TRAIL_EVENTS]
        while len(_trail) > MAX_TRAIL_CASES:
            _trail.popitem(last=False)


def case_trail(case_id: str) -> list[dict[str, str]]:
    """Audit events recorded for ``case_id`` in order: action, actor_id, timestamp (UTC ISO), status."""
    with _trail_lock:
        return [dict(e) for e in _trail.get(case_id, [])]


def configure_tracing(exporter: Any, *, simple: bool = False) -> Any:
    """Send audit spans to ``exporter``. ``simple=True`` exports synchronously (tests)."""
    global _provider
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor

    provider = TracerProvider(resource=Resource.create({"service.name": TRACER_NAME}))
    provider.add_span_processor((SimpleSpanProcessor if simple else BatchSpanProcessor)(exporter))
    _provider = provider
    return provider


def configure_from_env(env: Mapping[str, str] | None = None) -> str:
    """Pick an exporter from the environment; returns ``"otlp"`` or the span file path.

    ``OTEL_EXPORTER_OTLP_ENDPOINT`` selects OTLP/HTTP when ``opentelemetry-exporter-otlp-proto-http``
    is installed (a collector or SIEM then receives the spans). Otherwise spans are appended,
    one JSON object per line, to ``AUDIT_SPAN_FILE`` (default ``logs/audit_spans.jsonl``).
    """
    env = os.environ if env is None else env
    if env.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        try:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

            configure_tracing(OTLPSpanExporter())
            return "otlp"
        except ImportError:
            log.warning("OTLP endpoint set but the OTLP exporter is not installed; writing spans to a file")
    from opentelemetry.sdk.trace.export import ConsoleSpanExporter

    path = Path(env.get("AUDIT_SPAN_FILE") or DEFAULT_SPAN_FILE)
    path.parent.mkdir(parents=True, exist_ok=True)
    global _span_file
    reset_tracing()
    handle = _span_file = open(path, "a", encoding="utf-8")
    configure_tracing(
        ConsoleSpanExporter(out=handle, formatter=lambda span: span.to_json(indent=None) + "\n"), simple=True
    )
    return str(path)


def reset_tracing() -> None:
    global _provider, _span_file
    if _provider is not None:
        _provider.shutdown()
    _provider = None
    if _span_file is not None:
        _span_file.close()
        _span_file = None


def _tracer() -> trace.Tracer:
    return (_provider or trace.get_tracer_provider()).get_tracer(TRACER_NAME)


@contextmanager
def audit_span(name: str, *, case_id: str, actor: str, **attrs: Any) -> Iterator[trace.Span]:
    """Open an audit span named ``name`` (e.g. ``tool.detect_structuring``, ``llm.chat``)."""
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    outcome = "ok"
    try:
        with _tracer().start_as_current_span(name) as span:
            span.set_attribute("case.id", case_id)
            span.set_attribute("actor.id", actor)
            for key, value in attrs.items():
                if isinstance(value, (str, bool, int, float)):
                    span.set_attribute(key, value)
            try:
                yield span
            except Exception as exc:
                span.set_status(Status(StatusCode.ERROR, type(exc).__name__))
                span.set_attribute("error.type", type(exc).__name__)
                raise
    except BaseException:
        outcome = "error"
        raise
    finally:
        _record(case_id, name, actor, started, outcome)
