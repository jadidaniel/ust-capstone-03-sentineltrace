"""OpenTelemetry setup, span helper and metric instruments (TECH_SPEC section 10).

Privacy (PRD NFR-07): spans and metrics carry identifiers and counts only. A span
attribute is kept only when its key is in ``ALLOWED_SPAN_ATTRIBUTES`` and its value
is a short primitive; anything else is dropped and counted in
``span_attribute_dropped_total``. Exceptions are not recorded as span events
(their messages can hold values); the span gets the exception class name only.

Export: with ``OTEL_EXPORTER_OTLP_ENDPOINT`` set, spans and metrics go to that
collector over OTLP/HTTP. Without it, the providers have no exporter or reader
attached, so nothing leaves the process. A failure to build the exporters is logged
(by exception type) and the app runs without export.

State: one telemetry configuration is active per process. ``configure_telemetry``
replaces it; the app factory calls it once and the app's lifespan shuts it down.
The OpenTelemetry global providers are not used, so repeated configuration in tests
does not hit the SDK's "override not allowed" warning.
"""

import logging
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Final

from opentelemetry.metrics import CallbackOptions, Counter, Histogram, Observation
from opentelemetry.metrics import Meter as OtelMeter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import (
    MetricExporter,
    MetricReader,
    PeriodicExportingMetricReader,
)
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    SimpleSpanProcessor,
    SpanExporter,
)
from opentelemetry.trace import Span, Status, StatusCode

from app.core.settings import Settings

log = logging.getLogger(__name__)

INSTRUMENTATION_SCOPE: Final[str] = "sentineltrace"

# The only span attribute keys a caller may set (TECH_SPEC section 10).
ALLOWED_SPAN_ATTRIBUTES: Final[frozenset[str]] = frozenset(
    {
        "tenant.id",
        "actor.id",
        "case.id",
        "model.provider",
        "model.purpose",
        "guardrail.control",
        "guardrail.decision",
        "job.queue",
    }
)

MAX_ATTRIBUTE_TEXT_LENGTH: Final[int] = 128

_OTLP_TRACES_PATH: Final[str] = "/v1/traces"
_OTLP_METRICS_PATH: Final[str] = "/v1/metrics"
_METRIC_EXPORT_INTERVAL_MS: Final[int] = 60_000


@dataclass(frozen=True)
class Instruments:
    """Metric instruments named as in TECH_SPEC section 10."""

    drafting_duration_seconds: Histogram
    llm_fallback_total: Counter
    guardrail_block_total: Counter
    job_failures_total: Counter
    audit_write_failures_total: Counter
    http_request_duration_seconds: Histogram
    span_attribute_dropped_total: Counter


class Telemetry:
    """The providers and instruments of one configuration."""

    def __init__(
        self,
        tracer_provider: TracerProvider,
        meter_provider: MeterProvider,
        queue_depths: dict[str, int],
        *,
        exporting: bool,
    ) -> None:
        self.tracer_provider = tracer_provider
        self.meter_provider = meter_provider
        self.queue_depths = queue_depths
        self.exporting = exporting
        self.instruments = _build_instruments(
            meter_provider.get_meter(INSTRUMENTATION_SCOPE), queue_depths
        )

    def shutdown(self) -> None:
        """Flush and stop the providers. Never raises: telemetry must not fail the app."""
        for provider in (self.tracer_provider, self.meter_provider):
            try:
                provider.shutdown()
            except Exception as exc:
                log.warning("telemetry shutdown failed: %s", type(exc).__name__)


def _build_instruments(meter: OtelMeter, queue_depths: dict[str, int]) -> Instruments:
    def observe_queue_depth(options: CallbackOptions) -> Iterable[Observation]:
        return [Observation(depth, {"queue": queue}) for queue, depth in queue_depths.items()]

    meter.create_observable_gauge(
        "queue_depth",
        callbacks=[observe_queue_depth],
        description="Pending jobs per queue, set by the worker loop",
    )
    return Instruments(
        drafting_duration_seconds=meter.create_histogram(
            "drafting_duration_seconds", unit="s", description="Drafting job duration"
        ),
        llm_fallback_total=meter.create_counter(
            "llm_fallback_total", description="Model calls served by the fallback, by reason"
        ),
        guardrail_block_total=meter.create_counter(
            "guardrail_block_total", description="Guardrail blocks, by control"
        ),
        job_failures_total=meter.create_counter(
            "job_failures_total", description="Failed jobs, by queue"
        ),
        audit_write_failures_total=meter.create_counter(
            "audit_write_failures_total", description="Audit writes that failed (alert at 1)"
        ),
        http_request_duration_seconds=meter.create_histogram(
            "http_request_duration_seconds",
            unit="s",
            description="HTTP request duration, by route template, method and status class",
        ),
        span_attribute_dropped_total=meter.create_counter(
            "span_attribute_dropped_total",
            description="Span attributes dropped by the allowlist",
        ),
    )


def _noop_telemetry() -> Telemetry:
    return Telemetry(TracerProvider(), MeterProvider(), {}, exporting=False)


_active: Telemetry = _noop_telemetry()


def _resource(settings: Settings) -> Resource:
    return Resource.create(
        {
            "service.name": settings.otel_service_name,
            "deployment.environment.name": settings.environment.value,
        }
    )


def _otlp_exporters(endpoint: str) -> tuple[SpanExporter, MetricExporter]:
    from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    return (
        OTLPSpanExporter(endpoint=endpoint + _OTLP_TRACES_PATH),
        OTLPMetricExporter(endpoint=endpoint + _OTLP_METRICS_PATH),
    )


def configure_telemetry(
    settings: Settings,
    *,
    span_exporter: SpanExporter | None = None,
    metric_reader: MetricReader | None = None,
) -> Telemetry:
    """Build and activate the telemetry for this process.

    ``span_exporter`` and ``metric_reader`` are injection points for tests (an in-memory
    exporter and reader). When both are None and an OTLP endpoint is configured, OTLP/HTTP
    exporters are used. When neither applies, nothing is exported.
    """
    global _active
    tracer_provider = TracerProvider(resource=_resource(settings))
    meter_provider_readers: list[MetricReader] = []
    exporting = False

    if span_exporter is not None:
        tracer_provider.add_span_processor(SimpleSpanProcessor(span_exporter))
        exporting = True
    if metric_reader is not None:
        meter_provider_readers.append(metric_reader)
        exporting = True

    endpoint = settings.otel_exporter_otlp_endpoint
    if endpoint is not None and span_exporter is None and metric_reader is None:
        try:
            otlp_spans, otlp_metrics = _otlp_exporters(endpoint)
        except Exception as exc:
            log.warning("OTLP exporters not configured: %s", type(exc).__name__)
        else:
            tracer_provider.add_span_processor(BatchSpanProcessor(otlp_spans))
            meter_provider_readers.append(
                PeriodicExportingMetricReader(
                    otlp_metrics, export_interval_millis=_METRIC_EXPORT_INTERVAL_MS
                )
            )
            exporting = True

    meter_provider = MeterProvider(
        resource=_resource(settings), metric_readers=meter_provider_readers
    )
    _active = Telemetry(tracer_provider, meter_provider, {}, exporting=exporting)
    return _active


def active_telemetry() -> Telemetry:
    return _active


def activate_telemetry(telemetry: Telemetry) -> None:
    """Make an already-built configuration the active one (used by the app factory)."""
    global _active
    _active = telemetry


def queue_depth_setter() -> Callable[[str, int], None]:
    """Return a setter for the queue_depth gauge of the active configuration."""
    depths = _active.queue_depths

    def set_depth(queue: str, depth: int) -> None:
        depths[queue] = max(0, depth)

    return set_depth


def _is_allowed_value(value: object) -> bool:
    if isinstance(value, bool | int | float):
        return True
    return isinstance(value, str) and len(value) <= MAX_ATTRIBUTE_TEXT_LENGTH


def filter_span_attributes(attributes: Mapping[str, object]) -> dict[str, object]:
    """Keep allowlisted keys with short primitive values; count and drop the rest."""
    kept: dict[str, object] = {}
    dropped = 0
    for key, value in attributes.items():
        if key in ALLOWED_SPAN_ATTRIBUTES and _is_allowed_value(value):
            kept[key] = value
        else:
            dropped += 1
    if dropped:
        _active.instruments.span_attribute_dropped_total.add(dropped)
    return kept


def set_span_attributes(span: Span, attributes: Mapping[str, object]) -> None:
    for key, value in filter_span_attributes(attributes).items():
        span.set_attribute(key, value)


@contextmanager
def start_span(name: str, attributes: Mapping[str, object] | None = None) -> Iterator[Span]:
    """Open a span for one unit of work; attributes pass through the allowlist.

    An exception leaves the span in ERROR status with the exception class name as
    ``error.type``. The exception message is not recorded.
    """
    tracer = _active.tracer_provider.get_tracer(INSTRUMENTATION_SCOPE)
    with tracer.start_as_current_span(
        name, record_exception=False, set_status_on_exception=False
    ) as span:
        set_span_attributes(span, attributes or {})
        try:
            yield span
        except Exception as exc:
            span.set_attribute("error.type", type(exc).__name__)
            span.set_status(Status(StatusCode.ERROR, type(exc).__name__))
            raise
