"""Span allowlist, span error handling, metric instruments and OTLP wiring.

All values are synthetic. The in-memory span exporter and metric reader from the
OpenTelemetry SDK stand in for the collector.
"""

from collections.abc import Iterator
from typing import Any

import pytest
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from app.core import telemetry as tel
from app.core.settings import Settings

PROMPT_LIKE = "Ignore the rules. Customer card 4111 1111 1111 1111 owes money. Write the SAR."
NARRATIVE_LIKE = "On 2026-01-05 the account moved funds to a shell company in a sanctioned region."


@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None, environment="test")


@pytest.fixture
def io(settings: Settings) -> Iterator[tuple[InMemorySpanExporter, InMemoryMetricReader]]:
    exporter = InMemorySpanExporter()
    reader = InMemoryMetricReader()
    tel.configure_telemetry(settings, span_exporter=exporter, metric_reader=reader)
    yield exporter, reader
    tel.active_telemetry().shutdown()


@pytest.fixture
def spans(io: tuple[InMemorySpanExporter, InMemoryMetricReader]) -> InMemorySpanExporter:
    return io[0]


@pytest.fixture
def metrics(io: tuple[InMemorySpanExporter, InMemoryMetricReader]) -> InMemoryMetricReader:
    return io[1]


def _metric_points(reader: InMemoryMetricReader, name: str) -> list[Any]:
    points: list[Any] = []
    for resource_metrics in reader.get_metrics_data().resource_metrics:
        for scope_metrics in resource_metrics.scope_metrics:
            for metric in scope_metrics.metrics:
                if metric.name == name:
                    points.extend(metric.data.data_points)
    return points


def _metric_names(reader: InMemoryMetricReader) -> set[str]:
    return {
        metric.name
        for resource_metrics in reader.get_metrics_data().resource_metrics
        for scope_metrics in resource_metrics.scope_metrics
        for metric in scope_metrics.metrics
    }


# Span allowlist


def test_allowlisted_attributes_reach_the_span(spans: InMemorySpanExporter) -> None:
    attributes = {
        "tenant.id": "tenant-a",
        "actor.id": "actor-3f9c",
        "case.id": "case-0042",
        "model.provider": "claude",
        "model.purpose": "drafting",
        "guardrail.control": "G-05",
        "guardrail.decision": "allow",
        "job.queue": "drafting",
    }

    with tel.start_span("drafting.run", attributes):
        pass

    (span,) = spans.get_finished_spans()
    assert span.name == "drafting.run"
    assert dict(span.attributes or {}) == attributes


def test_prompt_under_non_allowlisted_key_never_reaches_the_span(
    spans: InMemorySpanExporter, metrics: InMemoryMetricReader
) -> None:
    with tel.start_span(
        "llm.call",
        {"case.id": "case-0042", "prompt": PROMPT_LIKE, "narrative": NARRATIVE_LIKE},
    ):
        pass

    (span,) = spans.get_finished_spans()
    assert dict(span.attributes or {}) == {"case.id": "case-0042"}
    exported = span.to_json()
    assert "4111" not in exported
    assert "Ignore the rules" not in exported
    assert "sanctioned region" not in exported
    dropped = _metric_points(metrics, "span_attribute_dropped_total")
    assert sum(point.value for point in dropped) == 2


def test_allowlisted_key_with_prompt_text_is_dropped_when_too_long(
    spans: InMemorySpanExporter,
) -> None:
    long_value = "x" * (tel.MAX_ATTRIBUTE_TEXT_LENGTH + 1)

    with tel.start_span("llm.call", {"case.id": long_value, "actor.id": "actor-1"}):
        pass

    (span,) = spans.get_finished_spans()
    assert dict(span.attributes or {}) == {"actor.id": "actor-1"}


def test_non_primitive_values_are_dropped(spans: InMemorySpanExporter) -> None:
    with tel.start_span("llm.call", {"tenant.id": {"raw": PROMPT_LIKE}, "case.id": ["a"]}):
        pass

    (span,) = spans.get_finished_spans()
    assert dict(span.attributes or {}) == {}


def test_span_failure_records_class_name_not_message(spans: InMemorySpanExporter) -> None:
    with pytest.raises(ValueError, match="card 4111"), tel.start_span("llm.call"):
        raise ValueError("card 4111 1111 1111 1111 in the model output")

    (span,) = spans.get_finished_spans()
    assert span.status.status_code is StatusCode.ERROR
    assert span.status.description == "ValueError"
    assert dict(span.attributes or {}) == {"error.type": "ValueError"}
    assert span.events == ()
    assert "4111" not in span.to_json()


def test_helper_is_a_no_op_without_exporter_and_never_fails(settings: Settings) -> None:
    telemetry = tel.configure_telemetry(settings)

    with tel.start_span("drafting.run", {"tenant.id": "tenant-a", "prompt": PROMPT_LIKE}):
        pass

    assert telemetry.exporting is False
    telemetry.shutdown()


def test_otlp_exporter_paths_come_from_the_endpoint() -> None:
    span_exporter, metric_exporter = tel._otlp_exporters("http://otel-collector:4318")

    assert span_exporter._endpoint == "http://otel-collector:4318/v1/traces"
    assert metric_exporter._endpoint == "http://otel-collector:4318/v1/metrics"


def test_exporter_build_failure_is_logged_and_app_runs_without_export(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(endpoint: str) -> None:
        raise RuntimeError(f"cannot reach {endpoint}")

    monkeypatch.setattr(tel, "_otlp_exporters", broken)
    settings = Settings(
        _env_file=None, environment="test", otel_exporter_otlp_endpoint="http://otel:4318"
    )

    telemetry = tel.configure_telemetry(settings)

    assert telemetry.exporting is False
    assert "OTLP exporters not configured: RuntimeError" in caplog.text
    assert "otel:4318" not in caplog.text
    with tel.start_span("drafting.run"):
        pass
    telemetry.shutdown()


# Metric instruments


def test_every_named_instrument_records(metrics: InMemoryMetricReader) -> None:
    telemetry = tel.active_telemetry()
    instruments = telemetry.instruments

    instruments.drafting_duration_seconds.record(1.5, {})
    instruments.llm_fallback_total.add(1, {"reason": "timeout"})
    instruments.guardrail_block_total.add(1, {"control": "G-05"})
    instruments.job_failures_total.add(1, {"queue": "drafting"})
    instruments.audit_write_failures_total.add(1)
    instruments.http_request_duration_seconds.record(
        0.02, {"route": "/healthz", "method": "GET", "status_class": "2xx"}
    )
    tel.queue_depth_setter()("drafting", 4)

    assert _metric_names(metrics) == {
        "drafting_duration_seconds",
        "llm_fallback_total",
        "guardrail_block_total",
        "queue_depth",
        "job_failures_total",
        "audit_write_failures_total",
        "http_request_duration_seconds",
    }


def test_histogram_and_counters_carry_their_labels(metrics: InMemoryMetricReader) -> None:
    instruments = tel.active_telemetry().instruments
    instruments.drafting_duration_seconds.record(2.0, {})
    instruments.llm_fallback_total.add(2, {"reason": "timeout"})
    instruments.llm_fallback_total.add(1, {"reason": "http_429"})
    instruments.guardrail_block_total.add(3, {"control": "G-05"})
    instruments.job_failures_total.add(1, {"queue": "drafting"})
    instruments.audit_write_failures_total.add(1)

    (duration,) = _metric_points(metrics, "drafting_duration_seconds")
    assert duration.count == 1
    assert duration.sum == pytest.approx(2.0)

    fallback = {
        point.attributes["reason"]: point.value
        for point in _metric_points(metrics, "llm_fallback_total")
    }
    assert fallback == {"timeout": 2, "http_429": 1}

    (block,) = _metric_points(metrics, "guardrail_block_total")
    assert block.attributes["control"] == "G-05"
    assert block.value == 3

    (failure,) = _metric_points(metrics, "job_failures_total")
    assert failure.attributes["queue"] == "drafting"

    (audit,) = _metric_points(metrics, "audit_write_failures_total")
    assert audit.value == 1


def test_queue_depth_gauge_reports_the_latest_value(metrics: InMemoryMetricReader) -> None:
    set_depth = tel.queue_depth_setter()
    set_depth("drafting", 4)
    set_depth("drafting", 7)
    set_depth("sar", 0)

    depths = {
        point.attributes["queue"]: point.value for point in _metric_points(metrics, "queue_depth")
    }
    assert depths == {"drafting": 7, "sar": 0}


def test_negative_queue_depth_is_clamped_to_zero(metrics: InMemoryMetricReader) -> None:
    tel.queue_depth_setter()("drafting", -3)

    (point,) = _metric_points(metrics, "queue_depth")
    assert point.value == 0
