"""Sign-in, sign-out and their audit events (FR-SEC-01, FR-SEC-02, FR-SEC-07, FR-AUD-01).

``begin`` builds the redirect to the IdP and the signed sign-in cookie (state, nonce, return
path). ``complete`` checks the cookie, the state, the code exchange, the ID token and the nonce,
then matches the user by IdP subject in the configured tenant, and issues the session token.

The IdP's claims only match or provision the user. An unknown user is refused unless
auto-provisioning is on and at least one claim value maps to an app role; an existing user keeps
the roles stored in the database, and those are what every later request reads. A user with no
stored role, or an inactive user, gets no session.

Every refusal after the sign-in cookie and state check records ``sign_in_failed``; one before it
is only logged, so an anonymous caller cannot fill the audit chain with a bare request. The audit
event is written in the same transaction as the action it records.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import re
import secrets
import uuid
from collections.abc import Callable
from typing import Final, NoReturn

from sqlalchemy.orm import Session

from app.core.session import LoginTransaction, SessionCodec
from app.modules.audit.schemas import AuditEventType, AuditRecorder
from app.modules.identity.models import ROLE_VALUES, AppUser, RoleAssignment
from app.modules.identity.repository import IdentityRepository
from app.modules.identity.schemas import (
    Authenticated,
    LoginResult,
    LoginStart,
    OidcClient,
    OidcError,
    SignInFailedError,
)
from app.modules.identity.service.roles import RoleMapper

log = logging.getLogger(__name__)

_RETURN_TO: Final[re.Pattern[str]] = re.compile(r"/(?!/)[A-Za-z0-9._~!$&'()*+,;=:@%/?#-]*")
_MAX_RETURN_TO: Final[int] = 512
_MAX_CODE: Final[int] = 2048


def safe_return_to(value: str | None) -> str:
    """A same-origin path, or ``/``. No scheme, host, backslash or protocol-relative form."""
    if (
        value
        and len(value) <= _MAX_RETURN_TO
        and _RETURN_TO.fullmatch(value)
        and not value.startswith("/api/")
    ):
        return value
    return "/"


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


class SignInService:
    def __init__(
        self,
        *,
        session_factory: Callable[[], Session],
        oidc: OidcClient,
        codec: SessionCodec,
        roles: RoleMapper,
        audit_factory: Callable[[Session], AuditRecorder],
        tenant_slug: str,
        redirect_uri: str,
        post_logout_redirect_uri: str,
        auto_provision: bool = False,
    ) -> None:
        self._session_factory = session_factory
        self._oidc = oidc
        self._codec = codec
        self._roles = roles
        self._audit_factory = audit_factory
        self._tenant_slug = tenant_slug
        self._redirect_uri = redirect_uri
        self._post_logout = post_logout_redirect_uri
        self._auto_provision = auto_provision

    # ------------------------------------------------------------------------- begin

    def begin(self, return_to: str | None) -> LoginStart:
        state = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(32)
        url = self._oidc.authorization_url(
            redirect_uri=self._redirect_uri,
            state=state,
            nonce=nonce,
            code_challenge=_challenge(self._codec.pkce_verifier(state)),
        )
        cookie = self._codec.issue_login(
            LoginTransaction(state=state, nonce=nonce, return_to=safe_return_to(return_to))
        )
        return LoginStart(redirect_url=url, login_cookie=cookie)

    # ----------------------------------------------------------------------- complete

    def complete(
        self, *, code: str | None, state: str | None, login_cookie: str | None
    ) -> LoginResult:
        transaction = self._codec.verify_login(login_cookie)
        if transaction is None:
            log.warning("sign-in refused: login_cookie_invalid")
            raise SignInFailedError("login_cookie_invalid")
        if not state or not hmac.compare_digest(state.encode("utf-8"), transaction.state.encode()):
            self._fail("state_mismatch", None)
        if not code or len(code) > _MAX_CODE:
            self._fail("code_missing", None)

        try:
            identity = self._oidc.complete(
                code=code,
                redirect_uri=self._redirect_uri,
                code_verifier=self._codec.pkce_verifier(transaction.state),
                nonce=transaction.nonce,
            )
        except OidcError as error:
            self._fail(f"idp_{error.reason}", None)

        mapped = self._roles.map(identity.claims)
        with self._session_factory() as session:
            repo = IdentityRepository(session)
            tenant = repo.get_tenant_by_slug(self._tenant_slug)
            if tenant is None:
                log.warning("sign-in refused: tenant_unknown")
                raise SignInFailedError("tenant_unknown")
            user = repo.get_user_by_subject(tenant.id, identity.subject)
            if user is None:
                if not (self._auto_provision and mapped):
                    self._fail_in(session, tenant.id, None, "user_unknown")
                user = AppUser(
                    id=uuid.uuid4(), tenant_id=tenant.id, external_subject=identity.subject
                )
                repo.add_user(user)
                for role, source in mapped:
                    repo.add_role(
                        RoleAssignment(
                            id=uuid.uuid4(),
                            tenant_id=tenant.id,
                            user_id=user.id,
                            role=role,
                            idp_group=source[:255],
                        )
                    )
            if not user.is_active:
                self._fail_in(session, tenant.id, user.id, "user_inactive")
            stored = [r for r in repo.roles_for_user(tenant.id, user.id) if r in ROLE_VALUES]
            if not stored:
                self._fail_in(session, tenant.id, user.id, "no_role")
            self._audit_factory(session).record(
                tenant_id=tenant.id,
                actor_id=user.id,
                case_id=None,
                event_type=AuditEventType.SIGN_IN,
            )
            session.commit()
            token = self._codec.issue(identity.subject, tenant.id)
        return LoginResult(session_token=token, return_to=transaction.return_to)

    # ------------------------------------------------------------------------ sign out

    def sign_out(self, caller: Authenticated | None) -> str | None:
        if caller is not None:
            with self._session_factory() as session:
                self._audit_factory(session).record(
                    tenant_id=caller.tenant_id,
                    actor_id=caller.user_id,
                    case_id=None,
                    event_type=AuditEventType.SIGN_OUT,
                )
                session.commit()
        try:
            return self._oidc.end_session_url(post_logout_redirect_uri=self._post_logout)
        except OidcError:
            return None

    # ------------------------------------------------------------------------ failures

    def _fail(self, reason: str, actor: uuid.UUID | None) -> NoReturn:
        """Refuse a sign-in whose cookie and state were valid; record it, then raise."""
        with self._session_factory() as session:
            tenant = IdentityRepository(session).get_tenant_by_slug(self._tenant_slug)
            if tenant is not None:
                self._fail_in(session, tenant.id, actor, reason)
        log.warning("sign-in refused: %s", reason)
        raise SignInFailedError(reason)

    def _fail_in(
        self, session: Session, tenant_id: uuid.UUID, actor: uuid.UUID | None, reason: str
    ) -> NoReturn:
        # Discard anything staged for this attempt (a provisioned user) before the audit row.
        session.rollback()
        self._audit_factory(session).record(
            tenant_id=tenant_id,
            actor_id=actor,
            case_id=None,
            event_type=AuditEventType.SIGN_IN_FAILED,
        )
        session.commit()
        log.warning("sign-in refused: %s", reason)
        raise SignInFailedError(reason)
