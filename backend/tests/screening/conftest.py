"""Screening fixtures: the migrated SQLite schema plus one tenant with a few users."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

import pytest
from sqlalchemy.orm import Session

from app.modules.audit.service import AuditWriter
from app.modules.identity.models import AppUser, Tenant
from app.modules.screening.schemas import ScreeningPrincipal
from tests.persistence.conftest import session, sqlite_engine  # noqa: F401

LIST_CSV = (
    b"entity_name,entity_type,list_source,program,country,status\n"
    b"Volkov Meridian Holdings,ENTITY,SYNTHETIC-TEST,SYN-PROG-A,XX,SANCTIONED\n"
    b"Desmond Argent Trading Co,ENTITY,SYNTHETIC-TEST,SYN-PROG-A,YY,SANCTIONED\n"
    b"Riverline Shadow Logistics,ENTITY,SYNTHETIC-TEST,SYN-PROG-B,ZZ,SANCTIONED\n"
    b"Ilse Marrow Kantor,INDIVIDUAL,SYNTHETIC-TEST,SYN-PEP-1,ZZ,PEP\n"
    b"Tomas Brindle Okafor,INDIVIDUAL,SYNTHETIC-TEST,SYN-PEP-1,XX,PEP\n"
)


@dataclass
class Scope:
    """Fake ``AccountScope``: a user reaches the accounts listed for them."""

    reach: dict[uuid.UUID, set[uuid.UUID]] = field(default_factory=dict)

    def can_reach_account(
        self,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
        roles: frozenset[str],
        account_id: uuid.UUID,
    ) -> bool:
        return account_id in self.reach.get(user_id, set())


@dataclass
class Screen:
    tenant_id: uuid.UUID
    other_tenant_id: uuid.UUID
    account_id: uuid.UUID
    users: dict[str, ScreeningPrincipal]
    scope: Scope
    audit: AuditWriter

    def who(self, name: str) -> ScreeningPrincipal:
        return self.users[name]


@pytest.fixture
def screen(session: Session) -> Screen:  # noqa: F811
    tenant = Tenant(id=uuid.uuid4(), slug="tenant-screen")
    other = Tenant(id=uuid.uuid4(), slug="tenant-screen-other")
    session.add_all([tenant, other])
    session.flush()
    roles = {
        "analyst": "analyst",
        "analyst_2": "analyst",
        "senior": "senior_investigator",
        "officer": "compliance_officer",
        "auditor": "auditor",
    }
    users: dict[str, ScreeningPrincipal] = {}
    for name, role in roles.items():
        row = AppUser(id=uuid.uuid4(), tenant_id=tenant.id, external_subject=f"sub-{name}")
        session.add(row)
        users[name] = ScreeningPrincipal(row.id, tenant.id, frozenset({role}))
    outsider = AppUser(id=uuid.uuid4(), tenant_id=other.id, external_subject="sub-outsider")
    session.add(outsider)
    users["outsider"] = ScreeningPrincipal(
        outsider.id, other.id, frozenset({"senior_investigator"})
    )
    session.flush()
    account = uuid.uuid4()
    scope = Scope(reach={users["analyst"].user_id: {account}, users["senior"].user_id: {account}})
    return Screen(tenant.id, other.id, account, users, scope, AuditWriter(session))
