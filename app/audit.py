"""OpenTelemetry audit spans for every tool call and model call (FR-09, guardrail #24).

Each span carries the case ID and actor. Attributes are limited to identifiers, counts and
provider/model names: never prompt text, narratives, or customer data. On error only the
exception class name is recorded, because messages can echo sensitive input.

Without ``configure_tracing`` the spans go to OpenTelemetry's global provider, which is a
no-op unless the host application installed one. Call ``configure_tracing`` with any
SpanExporter (OTLP, console, in-memory for tests) to collect them.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Iterator

from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode

TRACER_NAME = "sentineltrace"
_provider: Any | None = None  # set by configure_tracing; None means use the global provider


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


def reset_tracing() -> None:
    global _provider
    if _provider is not None:
        _provider.shutdown()
    _provider = None


def _tracer() -> trace.Tracer:
    return (_provider or trace.get_tracer_provider()).get_tracer(TRACER_NAME)


@contextmanager
def audit_span(name: str, *, case_id: str, actor: str, **attrs: Any) -> Iterator[trace.Span]:
    """Open an audit span named ``name`` (e.g. ``tool.detect_structuring``, ``llm.chat``)."""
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
