"""Application settings (TECH_SPEC section 9).

Non-secret values come from environment variables. Secrets are never stored on
the settings object: each one is named by a ``*_FILE`` variable that points at a
mounted file, and is read on demand through ``Settings.secret``. A ``.env`` file
is read only in the ``dev`` environment.

Error messages in this module name a variable and a rule. They never include a
configured value, a secret, or the contents of a secret file.
"""

import os
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal, Self
from urllib.parse import urlsplit

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

SecretName = Literal["database_password", "session_key", "oidc_client_secret", "audit_hash_key"]

_SECRET_FILE_FIELDS: dict[SecretName, str] = {
    "database_password": "database_password_file",
    "session_key": "session_key_file",
    "oidc_client_secret": "oidc_client_secret_file",
    "audit_hash_key": "audit_hash_key_file",
}

# Secrets that must be present and readable before the service starts in prod.
_REQUIRED_IN_PROD: tuple[SecretName, ...] = (
    "database_password",
    "session_key",
    "oidc_client_secret",
)


class Environment(StrEnum):
    DEV = "dev"
    TEST = "test"
    STAGING = "staging"
    PROD = "prod"


class SettingsError(Exception):
    """Invalid configuration. The message names a variable and a rule, never a value."""


def resolve_secret(variable: str, path: Path | None) -> SecretStr:
    """Read a secret from the file at ``path``.

    ``variable`` is the ``*_FILE`` variable name, used only in messages. The
    exception chain is cleared on purpose: a decode error would carry the raw
    bytes of the file, which is the secret.
    """
    if path is None:
        raise SettingsError(f"{variable} is not set")
    content: str | None
    try:
        content = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        content = None
    if content is None:
        raise SettingsError(f"{variable} must point to a readable UTF-8 file")
    value = content.strip()
    if not value:
        raise SettingsError(f"{variable} points to an empty file")
    return SecretStr(value)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    environment: Environment = Environment.DEV

    database_url: str | None = None
    database_password_file: Path | None = None

    session_key_file: Path | None = None

    oidc_issuer: str | None = None
    oidc_client_id: str | None = None
    oidc_client_secret_file: Path | None = None

    audit_hash_key_file: Path | None = None

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Read ``.env`` only in the dev environment."""
        requested: Any = init_settings().get(
            "environment", os.environ.get("ENVIRONMENT", Environment.DEV.value)
        )
        try:
            environment = Environment(str(requested).lower())
        except ValueError:
            raise SettingsError("ENVIRONMENT must be one of: dev, test, staging, prod") from None
        if environment is Environment.DEV:
            return (init_settings, env_settings, dotenv_settings)
        return (init_settings, env_settings)

    @field_validator("database_url")
    @classmethod
    def _reject_password_in_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            has_password = urlsplit(value).password is not None
        except ValueError:
            raise SettingsError("DATABASE_URL is not a valid URL") from None
        if has_password:
            raise SettingsError(
                "DATABASE_URL must not embed a password; use DATABASE_PASSWORD_FILE"
            )
        return value

    @model_validator(mode="after")
    def _require_production_inputs(self) -> Self:
        if self.environment is not Environment.PROD:
            return self
        if self.database_url is None:
            raise SettingsError("DATABASE_URL is required when ENVIRONMENT is prod")
        for name in _REQUIRED_IN_PROD:
            field = _SECRET_FILE_FIELDS[name]
            # Reads the file to prove it is present and non-empty; the value is discarded.
            resolve_secret(field.upper(), getattr(self, field))
        return self

    def secret(self, name: SecretName) -> SecretStr:
        """Return a secret read from its ``*_FILE`` path.

        Raises SettingsError if the path is unset, unreadable or empty.
        """
        field = _SECRET_FILE_FIELDS[name]
        return resolve_secret(field.upper(), getattr(self, field))
