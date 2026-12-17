"""S0.3 settings: rate limit, breaker and REDIS_URL (TECH_SPEC section 9)."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.settings import Settings, SettingsError

_S03_ENV_NAMES = (
    "REDIS_URL",
    "REDIS_URL_FILE",
    "RATE_LIMIT_PER_USER_MIN",
    "BREAKER_FAILURE_THRESHOLD",
    "BREAKER_COOLDOWN_S",
)


@pytest.fixture(autouse=True)
def _clean_s03_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in _S03_ENV_NAMES:
        monkeypatch.delenv(name, raising=False)


def test_defaults_match_the_tech_spec_and_prototype() -> None:
    settings = Settings(_env_file=None, environment="test")

    assert settings.rate_limit_per_user_min == 10
    assert settings.breaker_failure_threshold == 3
    assert settings.breaker_cooldown_s == 30.0
    assert settings.redis_url is None
    assert settings.redis_url_value() is None


def test_limits_are_read_from_environment_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RATE_LIMIT_PER_USER_MIN", "25")
    monkeypatch.setenv("BREAKER_FAILURE_THRESHOLD", "5")
    monkeypatch.setenv("BREAKER_COOLDOWN_S", "12.5")

    settings = Settings(_env_file=None, environment="test")

    assert (settings.rate_limit_per_user_min, settings.breaker_failure_threshold) == (25, 5)
    assert settings.breaker_cooldown_s == 12.5


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("RATE_LIMIT_PER_USER_MIN", "0"),
        ("BREAKER_FAILURE_THRESHOLD", "0"),
        ("BREAKER_COOLDOWN_S", "0"),
    ],
)
def test_out_of_range_limits_are_rejected(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValidationError):
        Settings(_env_file=None, environment="test")


def test_redis_url_from_file_is_secret_and_hidden_in_repr(tmp_path: Path) -> None:
    url_file = tmp_path / "redis_url"
    url_file.write_text("redis://:synthetic-redis-pw-1@cache.internal:6379/0\n", encoding="utf-8")

    settings = Settings(_env_file=None, environment="test", redis_url_file=url_file)

    value = settings.redis_url_value()
    assert value is not None
    assert value.get_secret_value() == "redis://:synthetic-redis-pw-1@cache.internal:6379/0"
    assert "synthetic-redis-pw-1" not in repr(value)
    assert "synthetic-redis-pw-1" not in repr(settings)


def test_redis_url_file_takes_precedence_over_redis_url(tmp_path: Path) -> None:
    url_file = tmp_path / "redis_url"
    url_file.write_text("redis://cache-b.internal:6379/1", encoding="utf-8")

    settings = Settings(
        _env_file=None,
        environment="test",
        redis_url="redis://cache-a.internal:6379/0",
        redis_url_file=url_file,
    )

    value = settings.redis_url_value()
    assert value is not None
    assert value.get_secret_value() == "redis://cache-b.internal:6379/1"


def test_plain_redis_url_is_used_when_no_file_is_set() -> None:
    settings = Settings(
        _env_file=None, environment="test", redis_url="redis://cache.internal:6379/0"
    )

    value = settings.redis_url_value()
    assert value is not None
    assert value.get_secret_value() == "redis://cache.internal:6379/0"


def test_redis_url_with_embedded_password_is_rejected() -> None:
    with pytest.raises(SettingsError, match="must not embed a password") as excinfo:
        Settings(
            _env_file=None,
            environment="test",
            redis_url="redis://:HUNTER2-SYNTHETIC@cache.internal:6379/0",
        )

    assert "HUNTER2-SYNTHETIC" not in str(excinfo.value)


def test_unreadable_redis_url_file_error_names_the_variable(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, environment="test", redis_url_file=tmp_path / "missing")

    with pytest.raises(SettingsError, match="REDIS_URL_FILE must point to a readable UTF-8 file"):
        settings.redis_url_value()
