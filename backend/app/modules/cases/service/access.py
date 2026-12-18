"""ReBAC for cases (FR-CASE-03).

A user reaches a case when the case's account is assigned to them directly or through a team.
A Compliance Officer reaches every case in the tenant. Everything is keyed on the caller's
tenant, so a case in another tenant is "not found", never "forbidden".
"""

from __future__ import annotations

import uuid
from collections.abc import Collection

from sqlalchemy.orm import Session

from app.modules.cases.models import Case
from app.modules.cases.repository import CaseRepository
from app.modules.cases.schemas import AccessDirectory, CaseAccessDeniedError, CasePrincipal


def visible_account_ids(
    principal: CasePrincipal, directory: AccessDirectory
) -> Collection[uuid.UUID] | None:
    """Accounts for list queries. ``None`` means the whole tenant (Compliance Officer)."""
    if principal.is_compliance_officer:
        return None
    return directory.visible_accounts(principal.tenant_id, principal.user_id)


def can_reach(principal: CasePrincipal, case: Case, directory: AccessDirectory) -> bool:
    if case.tenant_id != principal.tenant_id:
        return False
    if principal.is_compliance_officer:
        return True
    return case.account_id in directory.visible_accounts(principal.tenant_id, principal.user_id)


def load_case(
    session: Session,
    principal: CasePrincipal,
    case_id: uuid.UUID,
    directory: AccessDirectory,
    *,
    act: bool,
) -> Case:
    """Return the case or raise. ``act=True`` also needs a role that may act on cases."""
    case = CaseRepository(session).get_case(principal.tenant_id, case_id)
    if case is None:
        raise LookupError("case not found in this tenant")
    if not can_reach(principal, case, directory):
        raise CaseAccessDeniedError("no assignment reaches this case")
    if act and not principal.can_act:
        raise CaseAccessDeniedError("this role may not act on cases")
    return case
