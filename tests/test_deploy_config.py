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


def test_app_service_is_locked_down_and_matches_the_image_user():
    app = SERVICES["app"]
    assert app["user"] == "10001:10001"
    assert app["read_only"] is True
    assert app["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in app["security_opt"]
    assert "ports" not in app  # reachable only through ingress


def test_app_has_no_direct_internet_route():
    assert COMPOSE["networks"]["internal"]["internal"] is True
    assert SERVICES["app"]["networks"] == ["internal"]
    assert SERVICES["ollama"]["networks"] == ["internal"]  # private endpoint (#3)
    assert [n for n, s in SERVICES.items() if "egress" in s["networks"]] == ["egress-proxy"]
    assert [n for n, s in SERVICES.items() if "public" in s["networks"]] == ["ingress"]


def test_app_reaches_the_world_only_through_the_proxy_and_ollama_over_the_internal_network():
    env = SERVICES["app"]["environment"]
    assert env["HTTPS_PROXY"] == "http://egress-proxy:3128"
    assert env["OLLAMA_BASE_URL"] == "http://ollama:11434"
    assert "ollama" in env["NO_PROXY"]


def test_squid_allowlist_matches_the_application_allowlist():
    squid = (ROOT / "policies" / "squid.conf").read_text(encoding="utf-8")
    hosts = set(re.search(r"acl allowed_llm_hosts dstdomain (.+)", squid).group(1).split())
    assert hosts == EGRESS_ALLOWLIST - {"localhost", "127.0.0.1"}
    assert "http_access deny all" in squid
    allow_rules = re.findall(r"^http_access allow .+$", squid, re.M)
    assert allow_rules == ["http_access allow tunnel tls_port allowed_llm_hosts"]


def test_third_party_images_are_pinned_to_a_version():
    for name in ("ingress", "egress-proxy", "ollama"):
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
    assert {"langgraph", "opentelemetry-sdk", "opentelemetry-api", "jsonschema", "pyyaml", "duckdb", "streamlit"} <= packages
