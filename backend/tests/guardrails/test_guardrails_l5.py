# ruff: noqa: ANN001, ANN201, ANN202, PT018  (prototype style; see README)
"""L5 sandbox controls (guardrails #16 container isolation, #17 egress allowlist).

Static checks only: no Docker daemon and no network access are needed. The egress
test evaluates the Squid ACL text with a small matcher that implements the subset of
Squid semantics used in policies/squid.conf (dstdomain, port, method; first matching
http_access rule wins; no matching rule means deny). It does not replace a runtime
test against a running proxy.

Complements tests/test_deploy_config.py, which already checks the app user fields,
the internal network and the allowlist set equality; this file tests effective
runtime identity and the allowlist's decisions.
"""

import re

import yaml

from app.core.paths import repo_root

ROOT = repo_root()
DOCKERFILE = (ROOT / "Dockerfile").read_text(encoding="utf-8")
COMPOSE = yaml.safe_load((ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8"))
SQUID = (ROOT / "policies" / "squid.conf").read_text(encoding="utf-8")

EXPECTED_EGRESS_HOSTS = {"api.anthropic.com", "llmproxy.ustrnd.com"}


# ---------- helpers ----------


def dockerfile_instructions(text):
    """Return (KEYWORD, args) for each Dockerfile instruction, with continuations joined."""
    joined, buf = [], ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.endswith("\\"):
            buf += line[:-1] + " "
            continue
        joined.append(buf + line)
        buf = ""
    result = []
    for line in joined:
        keyword, _, args = line.partition(" ")
        result.append((keyword.upper(), args.strip()))
    return result


def image_user(text):
    users = [args for kw, args in dockerfile_instructions(text) if kw == "USER"]
    return users[-1] if users else None


def effective_user(dockerfile_text, compose_service):
    """Runtime user: compose `user:` overrides the image USER when set."""
    override = compose_service.get("user")
    return str(override) if override is not None else image_user(dockerfile_text)


def uid_of(user_spec):
    return user_spec.split(":")[0].strip()


def is_non_root(user_spec):
    uid = uid_of(user_spec or "")
    return uid.isdigit() and int(uid) != 0


def parse_squid(text):
    """Return (acls, rules). acls: name -> (type, [values]); rules: [(action, [acl names])]."""
    acls, rules = {"all": ("all", [])}, []  # Squid built-in ACL
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if parts[0] == "acl":
            acls[parts[1]] = (parts[2], parts[3:])
        elif parts[0] == "http_access":
            rules.append((parts[1], parts[2:]))
    return acls, rules


def _acl_matches(acl, host, port, method):
    kind, values = acl
    if kind == "all":
        return True
    if kind == "dstdomain":
        for v in values:
            if v.startswith("."):
                if host == v[1:] or host.endswith(v):
                    return True
            elif host == v:
                return True
        return False
    if kind == "port":
        return str(port) in values
    if kind == "method":
        return method.upper() in [v.upper() for v in values]
    raise ValueError(f"unsupported ACL type in test matcher: {kind}")


def squid_decision(text, method, host, port):
    """'allow' or 'deny' for one request, first matching http_access rule wins."""
    acls, rules = parse_squid(text)
    for action, names in rules:
        if all(_acl_matches(acls[n], host, port, method) for n in names):
            return action
    return "deny"


# ---------- P16: container isolation (non-root) ----------


def test_p16_image_runs_as_a_numeric_non_root_user_set_last_before_cmd():
    instructions = dockerfile_instructions(DOCKERFILE)
    user_idx = [i for i, (kw, _) in enumerate(instructions) if kw == "USER"]
    cmd_idx = [i for i, (kw, _) in enumerate(instructions) if kw == "CMD"]
    assert user_idx and cmd_idx
    # The final USER must come after every RUN (root-only setup) and before CMD.
    last_user = user_idx[-1]
    assert last_user < cmd_idx[-1]
    assert all(kw != "RUN" for kw, _ in instructions[last_user + 1 : cmd_idx[-1]])
    assert is_non_root(image_user(DOCKERFILE)), image_user(DOCKERFILE)


def test_p16_image_user_is_a_real_account_with_matching_ids():
    spec = image_user(DOCKERFILE)
    uid = uid_of(spec)
    gid = spec.split(":")[1] if ":" in spec else None
    assert re.search(rf"groupadd\s+--gid\s+{uid}\b", DOCKERFILE)
    assert re.search(rf"useradd\s+--uid\s+{uid}\s+--gid\s+{gid}\b", DOCKERFILE)
    assert "/usr/sbin/nologin" in DOCKERFILE  # no interactive shell for the service account


def test_p16_app_container_runs_as_the_same_non_root_user_as_the_image():
    app = COMPOSE["services"]["app"]
    runtime = effective_user(DOCKERFILE, app)
    assert is_non_root(runtime), runtime
    assert runtime == image_user(DOCKERFILE)


def test_p16_app_container_is_not_privileged_and_shares_no_host_namespace():
    app = COMPOSE["services"]["app"]
    assert app.get("privileged", False) is False
    assert app.get("network_mode") not in ("host",)
    assert app.get("pid") != "host"
    assert app.get("ipc") != "host"


# ---------- P17: egress allowlist ----------


def test_p17_squid_allowlist_is_exactly_the_anthropic_and_llm_proxy_hosts():
    acls, _ = parse_squid(SQUID)
    kind, values = acls["allowed_llm_hosts"]
    assert kind == "dstdomain"
    assert set(values) == EXPECTED_EGRESS_HOSTS


def test_p17_allowed_hosts_are_reachable_over_tls_only():
    for host in EXPECTED_EGRESS_HOSTS:
        assert squid_decision(SQUID, "CONNECT", host, 443) == "allow", host


def test_p17_outbound_to_an_unlisted_host_is_denied():
    for host in ("evil.example.net", "pastebin.com", "169.254.169.254", "exfil.attacker.test"):
        assert squid_decision(SQUID, "CONNECT", host, 443) == "deny", host


def test_p17_suffix_and_lookalike_hosts_are_denied():
    assert squid_decision(SQUID, "CONNECT", "api.anthropic.com.evil.example.net", 443) == "deny"
    assert squid_decision(SQUID, "CONNECT", "evilapi.anthropic.com", 443) == "deny"
    assert squid_decision(SQUID, "CONNECT", "llmproxy.ustrnd.com.attacker.test", 443) == "deny"


def test_p17_listed_hosts_are_denied_on_other_ports_and_plain_http():
    assert squid_decision(SQUID, "CONNECT", "api.anthropic.com", 80) == "deny"
    assert squid_decision(SQUID, "CONNECT", "api.anthropic.com", 8080) == "deny"
    assert squid_decision(SQUID, "GET", "api.anthropic.com", 80) == "deny"
    assert squid_decision(SQUID, "GET", "llmproxy.ustrnd.com", 443) == "deny"


def test_p17_deny_all_is_the_final_http_access_rule():
    _, rules = parse_squid(SQUID)
    assert rules[-1] == ("deny", ["all"])
    allow_rules = [r for r in rules if r[0] == "allow"]
    assert allow_rules == [("allow", ["tunnel", "tls_port", "allowed_llm_hosts"])]


def test_p17_api_reaches_outside_only_through_the_proxy():
    api = COMPOSE["services"]["api"]  # the only container that calls a model
    proxy = "http://egress-proxy:3128"
    assert api["environment"]["HTTPS_PROXY"] == proxy
    assert api["environment"]["HTTP_PROXY"] == proxy
    assert api["networks"] == ["internal"]
    ui = COMPOSE["services"]["app"]  # Streamlit has no outbound route to a model at all
    assert not {"HTTPS_PROXY", "HTTP_PROXY", "OLLAMA_BASE_URL"} & set(ui["environment"])
    assert COMPOSE["networks"]["internal"].get("internal") is True
