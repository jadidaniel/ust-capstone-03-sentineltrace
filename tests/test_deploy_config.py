"""Container and network config (guardrails #3, #16, #17). Static checks: no Docker daemon needed."""

import re
from pathlib import Path

import yaml

from app.guardrails.middleware import EGRESS_ALLOWLIST

ROOT = Path(__file__).resolve().parent.parent
DOCKERFILE = (ROOT / "Dockerfile").read_text(encoding="utf-8")
COMPOSE = yaml.safe_load((ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8"))
SERVICES = COMPOSE["services"]


def test_dockerfile_runs_as_a_numeric_non_root_user():
    users = re.findall(r"^USER\s+(\S+)", DOCKERFILE, re.M)
    assert users, "no USER instruction"
    uid = users[-1].split(":")[0]
    assert uid.isdigit() and int(uid) != 0
    assert "10001" in DOCKERFILE


def test_dockerfile_never_copies_secrets_or_the_whole_context():
    assert not re.search(r"^COPY\s+\.\s", DOCKERFILE, re.M)
    assert not re.search(r"^(COPY|ADD)\s+.*\.env", DOCKERFILE, re.M)
    ignore = (ROOT / ".dockerignore").read_text(encoding="utf-8").split()
    assert ".env" in ignore and ".venv" in ignore and ".git" in ignore


import pytest


@pytest.mark.parametrize("name", ["app", "api"])
def test_app_and_api_services_are_locked_down_and_match_the_image_user(name):
    service = SERVICES[name]
    assert service["user"] == "10001:10001"
    assert service["read_only"] is True
    assert service["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in service["security_opt"]
    assert "ports" not in service  # app only through ingress; api not published at all


def test_app_has_no_direct_internet_route():
    assert COMPOSE["networks"]["internal"]["internal"] is True
    assert SERVICES["app"]["networks"] == ["internal"]
    assert SERVICES["api"]["networks"] == ["internal"]
    assert SERVICES["ollama"]["networks"] == ["internal"]  # private endpoint (#3)
    assert [n for n, s in SERVICES.items() if "egress" in s["networks"]] == ["egress-proxy"]
    assert [n for n, s in SERVICES.items() if "public" in s["networks"]] == ["ingress"]


def test_api_reaches_the_world_only_through_the_proxy_and_ollama_over_the_internal_network():
    env = SERVICES["api"]["environment"]
    assert env["HTTPS_PROXY"] == "http://egress-proxy:3128"
    assert env["OLLAMA_BASE_URL"] == "http://ollama:11434"
    assert "ollama" in env["NO_PROXY"]


def test_ui_container_is_only_an_api_client():
    """The Streamlit container holds no secrets and has no proxy, model or ledger access (FR-08)."""
    app = SERVICES["app"]
    assert app["environment"] == {"API_BASE_URL": "http://api:8000"}
    assert "env_file" not in app and "volumes" not in app
    assert "api" in app["depends_on"]


def test_api_service_runs_the_factory_with_a_healthcheck_and_the_demo_issuer():
    api = SERVICES["api"]
    assert api["command"][:4] == ["uvicorn", "app.api:create_app", "--factory", "--host"]
    assert "/health" in " ".join(api["healthcheck"]["test"])
    assert api["env_file"] == ".env"  # API_TOKEN_SECRET and COMPLIANCE_OFFICERS come from .env, never the image


def test_squid_allowlist_matches_the_application_allowlist():
    squid = (ROOT / "policies" / "squid.conf").read_text(encoding="utf-8")
    hosts = set(re.search(r"acl allowed_llm_hosts dstdomain (.+)", squid).group(1).split())
    assert hosts == EGRESS_ALLOWLIST - {"localhost", "127.0.0.1"}
    assert "http_access deny all" in squid
    allow_rules = re.findall(r"^http_access allow .+$", squid, re.M)
    assert allow_rules == ["http_access allow tunnel tls_port allowed_llm_hosts"]


def test_third_party_images_are_pinned_to_a_version():
    for name in ("ingress", "egress-proxy", "ollama", "otel-collector"):
        image = SERVICES[name]["image"]
        assert ":" in image and not image.endswith((":latest", ":stable")), image


def test_ingress_is_unprivileged_and_proxies_websockets():
    assert "nginx-unprivileged" in SERVICES["ingress"]["image"]
    assert SERVICES["ingress"]["cap_drop"] == ["ALL"]
    nginx = (ROOT / "policies" / "nginx.conf").read_text(encoding="utf-8")
    assert "proxy_pass http://app:8501" in nginx and "Upgrade" in nginx


def test_requirements_cover_the_runtime_stack():
    packages = {
        re.split(r"[<>=\[ ]", line.strip().lstrip("\ufeff"))[0].lower()
        for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    }
    assert {
        "langgraph", "opentelemetry-sdk", "opentelemetry-api", "jsonschema", "pyyaml", "duckdb", "streamlit",
        "fastapi", "uvicorn", "pyjwt", "httpx",
    } <= packages


def test_otel_collector_is_internal_only_pinned_and_non_root():
    """FR-09: the collector receives the API's spans and nothing leaves the stack (#16, #17)."""
    collector = SERVICES["otel-collector"]
    assert not collector["image"].endswith((":latest", ":stable")) and ":" in collector["image"]
    assert collector["networks"] == ["internal"]
    assert "ports" not in collector and "expose" not in collector
    assert collector["user"] == "10001:10001"
    assert collector["read_only"] is True
    assert collector["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in collector["security_opt"]
    assert "./policies/otel-collector.yaml:/etc/otelcol/config.yaml:ro" in collector["volumes"]
    assert "env_file" not in collector


def test_collector_config_receives_otlp_http_and_has_no_external_exporter():
    config = yaml.safe_load((ROOT / "policies" / "otel-collector.yaml").read_text(encoding="utf-8-sig"))
    assert "http" in config["receivers"]["otlp"]["protocols"]
    assert set(config["exporters"]) <= {"debug", "file"}  # no otlp/otlphttp/http sink
    pipeline = config["service"]["pipelines"]["traces"]
    assert "otlp" in pipeline["receivers"]
    assert pipeline["exporters"] and set(pipeline["exporters"]) <= {"debug", "file"}


def test_api_exports_spans_to_the_collector_without_the_proxy():
    env = SERVICES["api"]["environment"]
    assert env["OTEL_EXPORTER_OTLP_ENDPOINT"] == "http://otel-collector:4318"
    assert "otel-collector" in env["NO_PROXY"]  # span export must not detour through the egress proxy
    assert "otel-collector" in SERVICES["api"]["depends_on"]


def test_otlp_exporter_is_pinned_in_requirements():
    lines = (ROOT / "requirements.txt").read_text(encoding="utf-8-sig").splitlines()
    assert any(re.fullmatch(r"opentelemetry-exporter-otlp-proto-http==\S+", line.strip()) for line in lines)


def test_squid_logs_to_a_file_the_proxy_user_can_write():
    """/dev/stdout is not writable by squid's unprivileged user in Docker; the proxy crash-looped on it."""
    squid = (ROOT / "policies" / "squid.conf").read_text(encoding="utf-8")
    assert "/dev/stdout" not in squid and "/var/log/squid/" in squid


def test_api_service_names_the_internal_ollama_host_for_the_p03_startup_check():
    assert SERVICES["api"]["environment"]["OLLAMA_INTERNAL_HOSTS"] == "ollama"


def test_image_ships_the_mcp_config_the_p15_startup_check_reads():
    assert re.search(r"^COPY\s+\.mcp\.json\s", DOCKERFILE, re.M)
    assert ".mcp.json" not in (ROOT / ".dockerignore").read_text(encoding="utf-8").split()


def test_image_ships_the_cnn_engine_and_its_weights_without_a_runtime_download():
    assert re.search(r"pip install .*torch", DOCKERFILE) and "facenet-pytorch==2.6.0" in DOCKERFILE
    assert "--no-deps" in DOCKERFILE  # facenet-pytorch pins an old torch; install it without dependencies
    # The weights are fetched in a build step, before the non-root USER line, so the container needs no internet.
    fetch = DOCKERFILE.index("fetch_face_model.py")
    assert re.search(r"^RUN\s+python\s+scripts/fetch_face_model\.py", DOCKERFILE, re.M)
    assert fetch < DOCKERFILE.index("USER 10001")
