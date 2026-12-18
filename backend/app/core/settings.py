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

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

SecretName = Literal[
    "database_password",
    "session_key",
    "oidc_client_secret",
    "audit_hash_key",
    "redis_url",
    "tokenization_key",
]

_SECRET_FILE_FIELDS: dict[SecretName, str] = {
    "database_password": "database_password_file",
    "session_key": "session_key_file",
    "oidc_client_secret": "oidc_client_secret_file",
    "audit_hash_key": "audit_hash_key_file",
    "redis_url": "redis_url_file",
    "tokenization_key": "tokenization_key_file",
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
    # Sign-in (identity module). The browser-facing origin of the app (scheme and host, no path):
    # it builds the redirect URI and is the only Origin accepted on state-changing requests.
    public_base_url: str | None = None
    # The tenant every sign-in belongs to (a single-tenant deployment). Unset: sign-in is off.
    oidc_tenant_slug: str | None = None
    # Where the IdP's discovery document is fetched when that differs from the issuer URL
    # (for example a container-internal host). Its ``issuer`` must still equal OIDC_ISSUER.
    oidc_discovery_url: str | None = None
    # Claim that lists the user's IdP roles or groups (dotted path allowed), and an optional JSON
    # file mapping an IdP value to an app role. Unmapped values grant nothing (FR-SEC-02).
    oidc_role_claim: str = Field(default="roles", min_length=1, max_length=128)
    oidc_role_map_file: Path | None = None
    # Create the user (and its roles) at first sign-in. Off: an unknown user is refused.
    oidc_auto_provision: bool = False
    # Idle timeout of the session cookie (FR-SEC-07). The 8 h absolute limit is fixed.
    session_idle_minutes: int = Field(default=30, ge=1, le=480)

    audit_hash_key_file: Path | None = None
    # HMAC key for account tokenization (FR-ING-03). Unset: card and IBAN identifiers are refused.
    tokenization_key_file: Path | None = None

    # Composition root (app/composition.py): the screening list file for KYC. Unset means the
    # KYC routes answer 503 (fail closed).
    watchlist_file: Path | None = None

    # Guidance retrieval (ADR-007, FR-RAG). Off unless RAG_ENABLED is true; then the embedding
    # model must be pinned (name, revision, weights digest) or startup refuses. The weights are
    # read from RAG_MODEL_DIR only; nothing is downloaded at runtime.
    rag_enabled: bool = False
    rag_corpus_dir: Path | None = None
    rag_top_k: int = Field(default=4, ge=1, le=20)
    rag_similarity_floor: float = Field(default=0.30, ge=-1.0, le=1.0)
    rag_embedding_model: str | None = None
    rag_embedding_revision: str | None = None
    rag_embedding_digest: str | None = None
    rag_model_dir: Path | None = None

    # Observability (TECH_SPEC section 9). No secret: the OTLP endpoint must not carry credentials.
    otel_exporter_otlp_endpoint: str | None = None
    otel_service_name: str = Field(default="sentineltrace-api", min_length=1, max_length=64)
    # S0.3: rate limits and breaker (TECH_SPEC section 9). Defaults: the prototype values
    # (app/guardrails/l1_gateway.py CircuitBreaker: 3 failures, 30 s cool-down) and 10 per
    # minute per user on drafting and onboarding routes.
    redis_url: str | None = None  # no password in this value; use REDIS_URL_FILE for auth
    redis_url_file: Path | None = None
    # ADR-004: "inprocess" (default, a thread pool in the API process) or "celery" (outbox, relay
    # and a separate worker over Redis; needs REDIS_URL or REDIS_URL_FILE). The visibility
    # timeout must exceed the job lease (10 min); the queue wiring refuses a smaller value.
    queue_backend: Literal["inprocess", "celery"] = "inprocess"
    celery_visibility_timeout_s: int = Field(default=3600, ge=60)
    rate_limit_per_user_min: int = Field(default=10, ge=1)
    breaker_failure_threshold: int = Field(default=3, ge=1)
    breaker_cooldown_s: float = Field(default=30.0, gt=0)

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

    @field_validator("otel_exporter_otlp_endpoint")
    @classmethod
    def _check_otlp_endpoint(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        candidate = value.strip()
        try:
            parts = urlsplit(candidate)
            _ = parts.port  # raises ValueError for a malformed port
        except ValueError:
            raise SettingsError("OTEL_EXPORTER_OTLP_ENDPOINT is not a valid URL") from None
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise SettingsError("OTEL_EXPORTER_OTLP_ENDPOINT must be an http or https URL")
        if parts.username is not None or parts.password is not None:
            raise SettingsError("OTEL_EXPORTER_OTLP_ENDPOINT must not embed credentials")
        return candidate.rstrip("/")

    @field_validator("public_base_url", "oidc_issuer", "oidc_discovery_url")
    @classmethod
    def _check_http_url(cls, value: str | None, info: Any) -> str | None:  # noqa: ANN401
        if value is None or not value.strip():
            return None
        name = str(info.field_name).upper()
        candidate = value.strip()
        try:
            parts = urlsplit(candidate)
            _ = parts.port
        except ValueError:
            raise SettingsError(f"{name} is not a valid URL") from None
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise SettingsError(f"{name} must be an http or https URL")
        if parts.username is not None or parts.password is not None:
            raise SettingsError(f"{name} must not embed credentials")
        if info.field_name == "public_base_url":
            if parts.path not in ("", "/") or parts.query or parts.fragment:
                raise SettingsError("PUBLIC_BASE_URL must be an origin: scheme, host and port only")
            return f"{parts.scheme}://{parts.netloc}"
        return candidate.rstrip("/")

    @field_validator("redis_url")
    @classmethod
    def _reject_password_in_redis_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            has_password = urlsplit(value).password is not None
        except ValueError:
            raise SettingsError("REDIS_URL is not a valid URL") from None
        if has_password:
            raise SettingsError("REDIS_URL must not embed a password; use REDIS_URL_FILE")
        return value

    @model_validator(mode="after")
    def _require_production_inputs(self) -> Self:
        if self.environment is not Environment.PROD:
            return self
        if self.database_url is None:
            raise SettingsError("DATABASE_URL is required when ENVIRONMENT is prod")
        for variable, url in (
            ("OIDC_ISSUER", self.oidc_issuer),
            ("OIDC_DISCOVERY_URL", self.oidc_discovery_url),
            ("PUBLIC_BASE_URL", self.public_base_url),
        ):
            if url is not None and not url.startswith("https://"):
                raise SettingsError(f"{variable} must be https when ENVIRONMENT is prod")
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

    def redis_url_value(self) -> SecretStr | None:
        """Return the Redis URL: from REDIS_URL_FILE when set (authenticated), else REDIS_URL.

        Returns None when neither is set, so the caller can fail closed on limits.
        """
        if self.redis_url_file is not None:
            return self.secret("redis_url")
        if self.redis_url is not None:
            return SecretStr(self.redis_url)
        return None
