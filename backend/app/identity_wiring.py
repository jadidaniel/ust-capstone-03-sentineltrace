"""Builds the sign-in runtime from settings (composition side, like ``kyc_wiring``).

Fails closed: with no session key there is no codec, so no session can exist; with no complete
IdP configuration (issuer, client ID, client secret file, public base URL, tenant slug) the
sign-in routes answer 503 and nothing else changes. ``oidc`` lets tests pass a fake provider.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

import httpx
from fastapi import FastAPI, Request
from sqlalchemy.orm import Session

from app.core.session import SessionCodec
from app.core.settings import Settings, SettingsError
from app.modules.audit.schemas import AuditRecorder
from app.modules.identity.api import IdentityRuntime, configure_identity
from app.modules.identity.schemas import Authenticated, OidcClient
from app.modules.identity.service.oidc import HttpOidcClient
from app.modules.identity.service.roles import RoleMapper, load_role_map
from app.modules.identity.service.signin import SignInService

log = logging.getLogger(__name__)

CALLBACK_PATH = "/api/v1/auth/callback"
POST_LOGOUT_PATH = "/login"
_HTTP_TIMEOUT_S = 5.0


def _http_oidc(settings: Settings) -> OidcClient | None:
    if not (settings.oidc_issuer and settings.oidc_client_id and settings.oidc_client_secret_file):
        return None

    def client_secret() -> str:
        return settings.secret("oidc_client_secret").get_secret_value()

    try:
        client_secret()  # refuse to start sign-in with an unreadable or empty secret file
    except SettingsError:
        log.warning("OIDC client secret file is not usable: sign-in is off")
        return None
    return HttpOidcClient(
        issuer=settings.oidc_issuer,
        client_id=settings.oidc_client_id,
        client_secret=client_secret,
        http=httpx.Client(timeout=_HTTP_TIMEOUT_S, follow_redirects=False),
        discovery_url=settings.oidc_discovery_url,
    )


def attach_identity(
    app: FastAPI,
    settings: Settings,
    *,
    session_factory: Callable[[], Session],
    codec: SessionCodec | None,
    authenticate: Callable[[Request], Authenticated | None],
    audit_factory: Callable[[Session], AuditRecorder],
    oidc: OidcClient | None = None,
) -> bool:
    """Attach the sign-in routes' runtime. Returns True when sign-in is live."""
    provider = oidc if oidc is not None else _http_oidc(settings)
    base = settings.public_base_url
    ops: SignInService | None = None
    if codec is not None and provider is not None and base and settings.oidc_tenant_slug:
        ops = SignInService(
            session_factory=session_factory,
            oidc=provider,
            codec=codec,
            roles=RoleMapper(load_role_map(settings.oidc_role_map_file), settings.oidc_role_claim),
            audit_factory=audit_factory,
            tenant_slug=settings.oidc_tenant_slug,
            redirect_uri=f"{base}{CALLBACK_PATH}",
            post_logout_redirect_uri=f"{base}{POST_LOGOUT_PATH}",
            auto_provision=settings.oidc_auto_provision,
        )
    else:
        log.warning("sign-in is not fully configured: /auth/login answers 503")
    configure_identity(
        app,
        IdentityRuntime(ops=ops, authenticate=authenticate, codec=codec),
        allowed_origin=base,
    )
    return ops is not None
