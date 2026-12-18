"""The port through which the sar module moves a case state (S1.3).

sar may not import cases internals (import-linter), so it depends on the ``CaseStatePort``
protocol in ``sar.schemas.ports`` and the composition root hands it this implementation.
SAR stage names map onto case states; stepping to a stage the case is already in is a no-op,
so a retried job does not fail.

Approving, rejecting and filing keep requiring a Compliance Officer: the port refuses
otherwise. "Filed" is the internal filing record only; nothing is sent to a regulator.
"""

from __future__ import annotations

import uuid
from typing import Protocol

from sqlalchemy.orm import Session

from app.modules.audit.schemas import AuditRecorder
from app.modules.cases.models import CaseState
from app.modules.cases.schemas import (
    AccessDirectory,
    CasePrincipal,
    CaseRuleError,
    SarStage,
)
from app.modules.cases.service.access import load_case
from app.modules.cases.service.lifecycle import advance_case

STAGE_TO_STATE: dict[SarStage, CaseState] = {
    SarStage.DRAFTED: CaseState.DRAFTING,
    SarStage.OFFICER_REVIEW: CaseState.OFFICER_REVIEW,
    SarStage.APPROVED: CaseState.APPROVED,
    SarStage.FILED: CaseState.FILED_INTERNAL,
    SarStage.REJECTED: CaseState.REJECTED,
}


class PrincipalLike(Protocol):
    @property
    def user_id(self) -> uuid.UUID: ...
    @property
    def tenant_id(self) -> uuid.UUID: ...
    @property
    def roles(self) -> frozenset[str]: ...


class CaseSarStatePort:
    def __init__(self, directory: AccessDirectory) -> None:
        self._directory = directory

    def advance(
        self,
        session: Session,
        *,
        principal: PrincipalLike,
        case_id: uuid.UUID,
        stage: str,
        audit: AuditRecorder,
    ) -> str:
        """Move the case to the state of ``stage`` and return the new state label."""
        try:
            target = STAGE_TO_STATE[SarStage(stage)]
        except ValueError:
            raise CaseRuleError("unknown SAR stage") from None
        who = CasePrincipal(principal.user_id, principal.tenant_id, frozenset(principal.roles))
        case = load_case(session, who, case_id, self._directory, act=True)
        if case.state == target.value:
            return target.value
        advance_case(
            session,
            who,
            case_id,
            target,
            expected_version=case.version,
            directory=self._directory,
            audit=audit,
        )
        return target.value
