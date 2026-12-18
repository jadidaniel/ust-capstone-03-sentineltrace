"""Alert and case queue with ReBAC applied inside the query (FR-CASE-01, FR-CASE-03)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from sqlalchemy.orm import Session

from app.modules.cases.models import Case
from app.modules.cases.repository import CaseRepository
from app.modules.cases.schemas import AccessDirectory, CaseListFilter, CasePrincipal
from app.modules.cases.service.access import visible_account_ids


def list_cases(
    session: Session,
    principal: CasePrincipal,
    criteria: CaseListFilter,
    *,
    directory: AccessDirectory,
    now: datetime,
) -> Sequence[Case]:
    """Cases the caller reaches. A caller with no assignment gets an empty list, not an error."""
    return CaseRepository(session).query_cases(
        principal.tenant_id,
        visible_account_ids(principal, directory),
        criteria,
        now=now,
    )
