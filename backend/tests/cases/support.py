"""A small synthetic world for the case tests: one tenant, five users, two accounts.

- ``analyst_a`` is assigned account X directly.
- ``member`` reaches account X only through ``team``.
- ``analyst_b`` is assigned account Y.
- ``lead`` is a senior investigator in the same team, so also reaches account X only.
- ``officer`` is a Compliance Officer with no assignment and reaches every case in the tenant.
- ``stranger`` is an analyst with no assignment. ``outsider`` belongs to another tenant.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.modules.audit.schemas import AuditEventType
from app.modules.cases.models import Alert, Case, Priority
from app.modules.cases.schemas import CasePrincipal
from app.modules.cases.service.lifecycle import open_case
from app.modules.identity.models import (
    AccountAssignment,
    AppUser,
    RoleAssignment,
    Team,
    TeamMember,
    Tenant,
)

NOW = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)


class RecordingAudit:
    """An ``AuditRecorder`` that keeps what it was asked to write."""

    def __init__(self) -> None:
        self.events: list[tuple[AuditEventType, uuid.UUID | None, str | None]] = []

    def record(
        self,
        *,
        tenant_id: uuid.UUID,
        actor_id: uuid.UUID | None,
        case_id: uuid.UUID | None,
        event_type: AuditEventType,
        payload_refs: tuple[str, ...] = (),
    ) -> None:
        self.events.append((event_type, case_id, payload_refs[0] if payload_refs else None))

    @property
    def types(self) -> list[str]:
        return [event[0].value for event in self.events]


@dataclass
class Directory:
    """A fake ``AccessDirectory`` built from the same facts the database holds."""

    accounts: dict[uuid.UUID, set[uuid.UUID]] = field(default_factory=dict)
    role_map: dict[uuid.UUID, frozenset[str]] = field(default_factory=dict)
    tenant_of: dict[uuid.UUID, uuid.UUID] = field(default_factory=dict)

    def visible_accounts(self, tenant_id: uuid.UUID, user_id: uuid.UUID) -> Collection[uuid.UUID]:
        if self.tenant_of.get(user_id) != tenant_id:  # every identity query is tenant-scoped
            return set()
        return self.accounts.get(user_id, set())

    def roles(self, tenant_id: uuid.UUID, user_id: uuid.UUID) -> frozenset[str]:
        if self.tenant_of.get(user_id) != tenant_id:
            return frozenset()
        return self.role_map.get(user_id, frozenset())


@dataclass
class World:
    tenant_id: uuid.UUID
    other_tenant_id: uuid.UUID
    acc_x: uuid.UUID
    acc_y: uuid.UUID
    users: dict[str, CasePrincipal]
    directory: Directory
    case_x: uuid.UUID
    case_y: uuid.UUID
    audit: RecordingAudit

    def who(self, name: str) -> CasePrincipal:
        return self.users[name]


def _user(session: Session, tenant_id: uuid.UUID, subject: str, role: str) -> AppUser:
    user = AppUser(id=uuid.uuid4(), tenant_id=tenant_id, external_subject=subject)
    session.add(user)
    session.flush()
    session.add(
        RoleAssignment(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            user_id=user.id,
            role=role,
            idp_group=f"grp-{role}",
        )
    )
    session.flush()
    return user


def build_world(session: Session) -> World:
    tenant = Tenant(id=uuid.uuid4(), slug="tenant-cases")
    other = Tenant(id=uuid.uuid4(), slug="tenant-other")
    session.add_all([tenant, other])
    session.flush()

    specs = {
        "analyst_a": "analyst",
        "member": "analyst",
        "analyst_b": "analyst",
        "lead": "senior_investigator",
        "officer": "compliance_officer",
        "stranger": "analyst",
        "auditor": "auditor",
    }
    rows = {name: _user(session, tenant.id, f"sub-{name}", role) for name, role in specs.items()}
    outsider = _user(session, other.id, "sub-outsider", "compliance_officer")

    acc_x, acc_y = uuid.uuid4(), uuid.uuid4()
    team = Team(id=uuid.uuid4(), tenant_id=tenant.id, name="Team Alpha")
    session.add(team)
    session.flush()
    for member in ("member", "lead"):
        session.add(TeamMember(tenant_id=tenant.id, team_id=team.id, user_id=rows[member].id))
    session.add_all(
        [
            AccountAssignment(
                id=uuid.uuid4(), tenant_id=tenant.id, account_id=acc_x, user_id=rows["analyst_a"].id
            ),
            AccountAssignment(
                id=uuid.uuid4(), tenant_id=tenant.id, account_id=acc_x, team_id=team.id
            ),
            AccountAssignment(
                id=uuid.uuid4(), tenant_id=tenant.id, account_id=acc_y, user_id=rows["analyst_b"].id
            ),
        ]
    )
    session.flush()

    users: dict[str, CasePrincipal] = {
        name: CasePrincipal(row.id, tenant.id, frozenset({specs[name]}))
        for name, row in rows.items()
    }
    users["outsider"] = CasePrincipal(outsider.id, other.id, frozenset({"compliance_officer"}))

    directory = Directory(
        accounts={
            rows["analyst_a"].id: {acc_x},
            rows["member"].id: {acc_x},
            rows["lead"].id: {acc_x},
            rows["analyst_b"].id: {acc_y},
        },
        role_map={p.user_id: p.roles for p in users.values()},
        tenant_of={p.user_id: p.tenant_id for p in users.values()},
    )
    audit = RecordingAudit()
    cases = []
    for account in (acc_x, acc_y):
        alert = Alert(
            id=uuid.uuid4(),
            tenant_id=tenant.id,
            account_id=account,
            rule_version_id=uuid.uuid4(),
            observed_at=NOW - timedelta(hours=1),
        )
        session.add(alert)
        session.flush()
        cases.append(
            open_case(
                session,
                principal=None,
                tenant_id=tenant.id,
                alert_id=alert.id,
                account_id=account,
                priority=Priority.MEDIUM,
                now=NOW,
                audit=audit,
            )
        )
    session.commit()
    audit.events.clear()
    return World(
        tenant_id=tenant.id,
        other_tenant_id=other.id,
        acc_x=acc_x,
        acc_y=acc_y,
        users=users,
        directory=directory,
        case_x=cases[0].id,
        case_y=cases[1].id,
        audit=audit,
    )


def case_state(session: Session, case_id: uuid.UUID) -> tuple[str, int]:
    session.expire_all()
    case = session.get(Case, case_id)
    assert case is not None
    return case.state, case.version
