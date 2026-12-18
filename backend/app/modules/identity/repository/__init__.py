"""Persistence for tenants, users, roles, teams and account assignments.

Every query takes a tenant ID. Account visibility is resolved here at query level
(FR-CASE-03): a user sees an account through a direct assignment or a team assignment.
"""

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import select, union
from sqlalchemy.orm import Session

from app.modules.identity.models import (
    AccountAssignment,
    AppUser,
    RoleAssignment,
    Team,
    TeamMember,
    Tenant,
)


class IdentityRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def _add(self, row: Any) -> None:  # noqa: ANN401 (any ORM row of this module)
        self._session.add(row)
        self._session.flush()

    def get_tenant_by_slug(self, slug: str) -> Tenant | None:
        return self._session.scalars(select(Tenant).where(Tenant.slug == slug)).first()

    def add_user(self, user: AppUser) -> None:
        self._add(user)

    def get_user_by_subject(self, tenant_id: uuid.UUID, subject: str) -> AppUser | None:
        statement = select(AppUser).where(
            AppUser.tenant_id == tenant_id, AppUser.external_subject == subject
        )
        return self._session.scalars(statement).first()

    def add_role(self, assignment: RoleAssignment) -> None:
        self._add(assignment)

    def roles_for_user(self, tenant_id: uuid.UUID, user_id: uuid.UUID) -> Sequence[str]:
        statement = (
            select(RoleAssignment.role)
            .where(RoleAssignment.tenant_id == tenant_id, RoleAssignment.user_id == user_id)
            .order_by(RoleAssignment.role)
        )
        return self._session.scalars(statement).all()

    def add_team(self, team: Team) -> None:
        self._add(team)

    def add_team_member(self, member: TeamMember) -> None:
        self._add(member)

    def add_account_assignment(self, assignment: AccountAssignment) -> None:
        self._add(assignment)

    def accounts_visible_to(self, tenant_id: uuid.UUID, user_id: uuid.UUID) -> set[uuid.UUID]:
        """Account IDs the user may see: direct assignments plus those of the user's teams."""
        direct = select(AccountAssignment.account_id).where(
            AccountAssignment.tenant_id == tenant_id,
            AccountAssignment.user_id == user_id,
        )
        via_team = (
            select(AccountAssignment.account_id)
            .join(TeamMember, TeamMember.team_id == AccountAssignment.team_id)
            .where(
                AccountAssignment.tenant_id == tenant_id,
                TeamMember.user_id == user_id,
            )
        )
        return set(self._session.scalars(union(direct, via_team)).all())
