"""Settings resolve secrets from *_FILE paths and never leak values in errors."""

from pathlib import Path

import pytest

from app.core.settings import Environment, Settings, SettingsError

DB_URL = "postgresql+psycopg://sentinel_app@db.internal:5432/sentinel"


def _write_secret(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    return path


def _prod_settings(tmp_path: Path) -> dict[str, object]:
    return {
        "environment": Environment.PROD,
        "database_url": DB_URL,
        "database_password_file": _write_secret(tmp_path / "db_pw", "synthetic-db-pw-1\n"),
        "session_key_file": _write_secret(tmp_path / "session", "synthetic-session-key-1\n"),
        "oidc_client_secret_file": _write_secret(tmp_path / "oidc", "synthetic-oidc-secret-1\n"),
    }


def test_secret_resolves_from_file_path(tmp_path: Path) -> None:
    pw_file = _write_secret(tmp_path / "db_pw", "synthetic-db-pw-1\n")

    settings = Settings(_env_file=None, environment="test", database_password_file=pw_file)

    assert settings.secret("database_password").get_secret_value() == "synthetic-db-pw-1"


def test_secret_resolves_from_star_file_environment_variable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pw_file = _write_secret(tmp_path / "db_pw", "synthetic-db-pw-2")
    monkeypatch.setenv("DATABASE_PASSWORD_FILE", str(pw_file))

    settings = Settings(_env_file=None)

    assert settings.secret("database_password").get_secret_value() == "synthetic-db-pw-2"


def test_secret_repr_does_not_show_value(tmp_path: Path) -> None:
    pw_file = _write_secret(tmp_path / "db_pw", "synthetic-db-pw-3")
    settings = Settings(_env_file=None, environment="test", database_password_file=pw_file)

    assert "synthetic-db-pw-3" not in repr(settings.secret("database_password"))
    assert "synthetic-db-pw-3" not in repr(settings)


def test_unset_secret_file_error_names_variable_only(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, environment="test")

    with pytest.raises(SettingsError, match="DATABASE_PASSWORD_FILE is not set"):
        settings.secret("database_password")


def test_unreadable_secret_error_does_not_leak_value(tmp_path: Path) -> None:
    # Invalid UTF-8 makes read_text raise; the decode error would carry the raw bytes.
    bad_file = tmp_path / "db_pw"
    bad_file.write_bytes(b"\xff\xfeLEAK-SENTINEL-VALUE")
    settings = Settings(_env_file=None, environment="test", database_password_file=bad_file)

    with pytest.raises(SettingsError) as excinfo:
        settings.secret("database_password")

    message = str(excinfo.value)
    assert "DATABASE_PASSWORD_FILE" in message
    assert "LEAK-SENTINEL" not in message
    assert "LEAK-SENTINEL" not in repr(excinfo.value)
    assert excinfo.value.__context__ is None
    assert excinfo.value.__cause__ is None


def test_empty_secret_file_is_rejected(tmp_path: Path) -> None:
    empty = _write_secret(tmp_path / "db_pw", "   \n")
    settings = Settings(_env_file=None, environment="test", database_password_file=empty)

    with pytest.raises(SettingsError, match="DATABASE_PASSWORD_FILE points to an empty file"):
        settings.secret("database_password")


def test_prod_refuses_to_start_without_secret_files() -> None:
    with pytest.raises(SettingsError, match="DATABASE_PASSWORD_FILE is not set"):
        Settings(_env_file=None, environment="prod", database_url=DB_URL)


def test_prod_refuses_when_a_required_secret_file_is_missing(tmp_path: Path) -> None:
    kwargs = _prod_settings(tmp_path)
    kwargs["session_key_file"] = tmp_path / "does-not-exist"

    with pytest.raises(SettingsError, match="SESSION_KEY_FILE must point to a readable UTF-8 file"):
        Settings(_env_file=None, **kwargs)


def test_prod_starts_when_required_secret_files_are_present(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, **_prod_settings(tmp_path))

    assert settings.environment is Environment.PROD
    assert settings.secret("oidc_client_secret").get_secret_value() == "synthetic-oidc-secret-1"


def test_prod_ignores_dotenv_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pw_file = _write_secret(tmp_path / "db_pw", "synthetic-db-pw-4")
    (tmp_path / ".env").write_text(
        f"DATABASE_PASSWORD_FILE={pw_file}\nSESSION_KEY_FILE={pw_file}\n"
        f"OIDC_CLIENT_SECRET_FILE={pw_file}\nDATABASE_URL={DB_URL}\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ENVIRONMENT", "prod")
    monkeypatch.setenv("DATABASE_URL", DB_URL)

    # The .env file would supply the password file, but it is not read in prod.
    with pytest.raises(SettingsError, match="DATABASE_PASSWORD_FILE is not set"):
        Settings()


def test_dev_reads_dotenv_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pw_file = _write_secret(tmp_path / "db_pw", "synthetic-db-pw-5")
    (tmp_path / ".env").write_text(f"DATABASE_PASSWORD_FILE={pw_file}\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    settings = Settings()

    assert settings.environment is Environment.DEV
    assert settings.secret("database_password").get_secret_value() == "synthetic-db-pw-5"


def test_database_url_with_embedded_password_is_rejected() -> None:
    dsn = "postgresql+psycopg://sentinel_app:HUNTER2-SYNTHETIC@db.internal/sentinel"

    with pytest.raises(SettingsError, match="must not embed a password") as excinfo:
        Settings(_env_file=None, environment="test", database_url=dsn)

    assert "HUNTER2" not in str(excinfo.value)


def test_unknown_environment_is_rejected() -> None:
    with pytest.raises(SettingsError, match="ENVIRONMENT must be one of"):
        Settings(_env_file=None, environment="production")


def test_telemetry_settings_defaults() -> None:
    settings = Settings(_env_file=None, environment="test")

    assert settings.otel_exporter_otlp_endpoint is None
    assert settings.otel_service_name == "sentineltrace-api"


def test_telemetry_settings_read_standard_otel_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://otel-collector:4318/")
    monkeypatch.setenv("OTEL_SERVICE_NAME", "sentineltrace-test")

    settings = Settings(_env_file=None, environment="test")

    assert settings.otel_exporter_otlp_endpoint == "http://otel-collector:4318"
    assert settings.otel_service_name == "sentineltrace-test"


def test_empty_otlp_endpoint_means_no_export(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "   ")

    assert Settings(_env_file=None, environment="test").otel_exporter_otlp_endpoint is None


@pytest.mark.parametrize(
    "endpoint",
    [
        "ftp://otel-collector:4318",
        "otel-collector:4318",
        "http://user:synthetic-otlp-pw@otel-collector:4318",
        "http://otel-collector:notaport",
    ],
)
def test_otlp_endpoint_rejects_bad_values_without_echoing_them(
    endpoint: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", endpoint)

    with pytest.raises(SettingsError, match="OTEL_EXPORTER_OTLP_ENDPOINT") as info:
        Settings(_env_file=None, environment="test")

    assert "synthetic-otlp-pw" not in str(info.value)
