"""HTTP timing middleware: route template labels, status class, wiring in create_app."""

from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from opentelemetry.sdk.metrics.export import InMemoryMetricReader

from app.core import telemetry as tel
from app.core.http_metrics import route_template, status_class
from app.core.settings import Settings
from app.main import create_app


def _http_points(reader: InMemoryMetricReader) -> dict[tuple[str, str, str], int]:
    counts: dict[tuple[str, str, str], int] = {}
    for resource_metrics in reader.get_metrics_data().resource_metrics:
        for scope_metrics in resource_metrics.scope_metrics:
            for metric in scope_metrics.metrics:
                if metric.name != "http_request_duration_seconds":
                    continue
                for point in metric.data.data_points:
                    key = (
                        point.attributes["route"],
                        point.attributes["method"],
                        point.attributes["status_class"],
                    )
                    counts[key] = counts.get(key, 0) + point.count
    return counts


def _app_with_probe(reader: InMemoryMetricReader) -> FastAPI:
    settings = Settings(_env_file=None, environment="test")
    telemetry = tel.configure_telemetry(settings, metric_reader=reader)
    app = create_app(settings, telemetry=telemetry)

    @app.get("/probe/{case_id}")
    def probe(case_id: str) -> dict[str, Any]:
        return {"case_id": case_id}

    return app


def test_request_is_timed_with_route_template_label() -> None:
    reader = InMemoryMetricReader()
    app = _app_with_probe(reader)

    with TestClient(app) as client:
        assert client.get("/probe/ACC-000123").status_code == 200
        assert client.get("/probe/ACC-000456").status_code == 200
        assert client.get("/healthz").status_code == 200
        assert client.get("/readyz").status_code == 200
        assert client.get("/no/such/ACC-999").status_code == 404
        counts = _http_points(reader)

    assert counts[("/probe/{case_id}", "GET", "2xx")] == 2
    assert counts[("/healthz", "GET", "2xx")] == 1
    assert counts[("/readyz", "GET", "2xx")] == 1
    assert counts[("unmatched", "GET", "4xx")] == 1
    labels = " ".join(" ".join(key) for key in counts)
    assert "ACC-" not in labels


def test_raw_identifier_is_never_a_label_value() -> None:
    reader = InMemoryMetricReader()
    app = _app_with_probe(reader)

    with TestClient(app) as client:
        client.get("/probe/4111111111111111")
        counts = _http_points(reader)

    assert ("/probe/{case_id}", "GET", "2xx") in counts
    assert all("4111" not in " ".join(key) for key in counts)


def test_method_outside_the_fixed_set_is_labelled_other() -> None:
    reader = InMemoryMetricReader()
    app = _app_with_probe(reader)

    with TestClient(app) as client:
        client.request("PROPFIND", "/healthz")
        counts = _http_points(reader)

    assert any(key[1] == "OTHER" for key in counts)


def test_status_class_and_route_helpers() -> None:
    assert status_class(200) == "2xx"
    assert status_class(503) == "5xx"
    assert status_class(42) == "unknown"
    assert route_template({}) == "unmatched"
