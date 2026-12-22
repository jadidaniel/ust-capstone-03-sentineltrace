"""Role mapping from IdP claims and the sign-in settings."""

from pathlib import Path

import pytest

from app.core.settings import Settings, SettingsError
from app.modules.identity.service.roles import DEFAULT_ROLE_MAP, RoleMapper, load_role_map
from app.modules.identity.service.signin import safe_return_to


def test_default_map_covers_the_four_dev_roles() -> None:
    mapper = RoleMapper(load_role_map(None), "roles")

    claims = {"roles": ["analyst", "officer", "admin", "auditor"]}
    assert mapper.map(claims) == [
        ("admin", "admin"),
        ("analyst", "analyst"),
        ("auditor", "auditor"),
        ("compliance_officer", "officer"),
    ]


def test_unknown_values_grant_nothing() -> None:
    mapper = RoleMapper(DEFAULT_ROLE_MAP, "roles")

    assert mapper.map({"roles": ["superuser", "default-roles-sentineltrace-dev"]}) == []
    assert mapper.map({}) == []
    assert mapper.map({"roles": 7}) == []
    assert mapper.map({"roles": [1, None, {"a": 1}]}) == []


def test_a_group_path_prefix_is_ignored_and_a_dotted_claim_path_works() -> None:
    assert RoleMapper(DEFAULT_ROLE_MAP, "groups").map({"groups": ["/officer"]}) == [
        ("compliance_officer", "officer")
    ]
    nested = {"realm_access": {"roles": ["analyst"]}}
    assert RoleMapper(DEFAULT_ROLE_MAP, "realm_access.roles").map(nested) == [
        ("analyst", "analyst")
    ]


def test_a_map_file_may_not_name_an_unknown_app_role(tmp_path: Path) -> None:
    bad = tmp_path / "map.json"
    bad.write_text('{"x": "superadmin"}', encoding="utf-8")

    with pytest.raises(SettingsError) as info:
        load_role_map(bad)

    assert "superadmin" not in str(info.value)


def test_a_map_file_is_read(tmp_path: Path) -> None:
    good = tmp_path / "map.json"
    good.write_text('{"AML-Reviewers": "senior_investigator"}', encoding="utf-8")

    assert RoleMapper(load_role_map(good), "groups").map({"groups": ["AML-Reviewers"]}) == [
        ("senior_investigator", "AML-Reviewers")
    ]


@pytest.mark.parametrize("content", ["not json", "[1]", '{"a": 1}'])
def test_a_malformed_map_file_is_refused(tmp_path: Path, content: str) -> None:
    bad = tmp_path / "map.json"
    bad.write_text(content, encoding="utf-8")

    with pytest.raises(SettingsError):
        load_role_map(bad)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("/cases", "/cases"),
        ("/cases/123?tab=audit", "/cases/123?tab=audit"),
        (None, "/"),
        ("", "/"),
        ("//evil.example", "/"),
        ("/\\evil.example", "/"),
        ("https://evil.example", "/"),
        ("/api/v1/auth/logout", "/"),
        ("/" + "a" * 600, "/"),
    ],
)
def test_return_to_is_a_same_site_path_or_the_root(value: str | None, expected: str) -> None:
    assert safe_return_to(value) == expected


def test_public_base_url_is_an_origin() -> None:
    assert Settings(_env_file=None, public_base_url="https://app.test/").public_base_url == (
        "https://app.test"
    )
    for bad in ("https://app.test/path", "ftp://app.test", "https://u:p@app.test", "app.test"):
        with pytest.raises(SettingsError):
            Settings(_env_file=None, public_base_url=bad)


def test_idle_minutes_has_a_default_and_bounds() -> None:
    assert Settings(_env_file=None).session_idle_minutes == 30
    with pytest.raises(ValueError, match="session_idle_minutes"):
        Settings(_env_file=None, session_idle_minutes=0)


def test_prod_requires_https_for_the_issuer_and_the_public_url(tmp_path: Path) -> None:
    files = {}
    for name in ("database_password", "session_key", "oidc_client_secret"):
        path = tmp_path / f"{name}.txt"
        path.write_text("x" * 40, encoding="utf-8")
        files[f"{name}_file"] = path
    base = {
        "environment": "prod",
        "database_url": "postgresql://h/db",
        **files,
    }

    Settings(
        _env_file=None,
        **base,
        oidc_issuer="https://idp.example/realms/r",
        public_base_url="https://app.example",
    )
    with pytest.raises(SettingsError, match="OIDC_ISSUER must be https"):
        Settings(_env_file=None, **base, oidc_issuer="http://idp.example/realms/r")
    with pytest.raises(SettingsError, match="PUBLIC_BASE_URL must be https"):
        Settings(_env_file=None, **base, public_base_url="http://app.example")
