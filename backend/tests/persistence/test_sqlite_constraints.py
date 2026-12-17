"""Constraints that SQLite can express, checked against the migrated schema.

Each test names the constraint it expects in the error text where SQLite reports it.
"""

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine, inspect
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.modules.audit.models import AuditEvent
from app.modules.audit.service import AuditWriter
from app.modules.cases.models import CASE_STATE_VALUES, Case, CaseState
from app.modules.identity.models import AccountAssignment, Role, RoleAssignment, Team
from app.modules.sar.models import Approval, FilingRecord, SarDraft, SarVersion
from app.modules.sar.service import append_version, content_hash, create_draft
from tests.persistence.conftest import Seed

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
HASH = "a" * 64


def _version(session: Session, seed: Seed, content: str = "Synthetic draft text.") -> SarVersion:
    return append_version(
        session,
        tenant_id=seed.tenant_id,
        draft_id=seed.draft_id,
        author_id=seed.author_id,
        content=content,
        audit=AuditWriter(session),
    )


def test_draft_defaults_to_hitl_required(session: Session, seed: Seed) -> None:
    draft = session.get(SarDraft, seed.draft_id)

    assert draft is not None
    assert draft.requires_compliance_hitl is True


def test_hitl_false_on_insert_is_refused(session: Session, seed: Seed) -> None:
    session.add(
        SarDraft(
            id=uuid.uuid4(),
            tenant_id=seed.tenant_id,
            case_id=seed.case_id,
            author_id=seed.author_id,
            requires_compliance_hitl=False,
        )
    )

    with pytest.raises(IntegrityError, match="CHECK constraint failed"):
        session.flush()


def test_hitl_update_to_false_is_refused(session: Session, seed: Seed) -> None:
    draft = session.get(SarDraft, seed.draft_id)
    assert draft is not None
    draft.requires_compliance_hitl = False

    with pytest.raises(IntegrityError, match=r"ck_sar_draft_hitl_required|CHECK constraint"):
        session.flush()


def test_approver_equal_to_author_is_refused(session: Session, seed: Seed) -> None:
    version = _version(session, seed)
    session.add(
        Approval(
            id=uuid.uuid4(),
            tenant_id=seed.tenant_id,
            sar_draft_id=seed.draft_id,
            sar_version_id=version.id,
            author_id=seed.author_id,
            approver_id=seed.author_id,
            decision="approved",
            decided_at=T0,
        )
    )

    with pytest.raises(IntegrityError, match="ck_approval_not_self"):
        session.flush()


def test_approval_by_a_different_user_is_accepted(session: Session, seed: Seed) -> None:
    version = _version(session, seed)
    session.add(
        Approval(
            id=uuid.uuid4(),
            tenant_id=seed.tenant_id,
            sar_draft_id=seed.draft_id,
            sar_version_id=version.id,
            author_id=seed.author_id,
            approver_id=seed.approver_id,
            decision="approved",
            decided_at=T0,
        )
    )

    session.flush()


def test_approval_author_must_match_the_version_author(session: Session, seed: Seed) -> None:
    version = _version(session, seed)
    session.add(
        Approval(
            id=uuid.uuid4(),
            tenant_id=seed.tenant_id,
            sar_draft_id=seed.draft_id,
            sar_version_id=version.id,
            author_id=seed.approver_id,
            approver_id=seed.author_id,
            decision="approved",
            decided_at=T0,
        )
    )

    with pytest.raises(IntegrityError, match="FOREIGN KEY constraint failed"):
        session.flush()


@pytest.mark.parametrize("state", CASE_STATE_VALUES)
def test_every_fr_case_02_state_is_accepted(session: Session, seed: Seed, state: str) -> None:
    case = session.get(Case, seed.case_id)
    assert case is not None
    case.state = state

    session.flush()


@pytest.mark.parametrize("state", ["Open", "closed", "Filed", "", "New; DROP TABLE case"])
def test_unknown_case_state_is_refused(session: Session, seed: Seed, state: str) -> None:
    case = session.get(Case, seed.case_id)
    assert case is not None
    case.state = state

    with pytest.raises(IntegrityError, match="ck_case_state"):
        session.flush()


def test_case_state_enum_matches_fr_case_02() -> None:
    assert [state.value for state in CaseState] == [
        "New",
        "Assigned",
        "Investigating",
        "Drafting",
        "Officer review",
        "Approved",
        "Filed (internal)",
        "Rejected",
        "Closed",
    ]


def test_unknown_role_is_refused(session: Session, seed: Seed) -> None:
    session.add(
        RoleAssignment(
            id=uuid.uuid4(),
            tenant_id=seed.tenant_id,
            user_id=seed.author_id,
            role="superuser",
            idp_group="grp-unknown",
        )
    )

    with pytest.raises(IntegrityError, match="ck_role_assignment_role"):
        session.flush()


def test_each_known_role_is_accepted(session: Session, seed: Seed) -> None:
    for role in Role:
        session.add(
            RoleAssignment(
                id=uuid.uuid4(),
                tenant_id=seed.tenant_id,
                user_id=seed.author_id,
                role=role.value,
                idp_group=f"grp-{role.value}",
            )
        )
    session.flush()


def test_role_assignment_user_must_belong_to_the_same_tenant(session: Session, seed: Seed) -> None:
    session.add(
        RoleAssignment(
            id=uuid.uuid4(),
            tenant_id=seed.tenant_id,
            user_id=seed.other_tenant_user_id,
            role=Role.ANALYST.value,
            idp_group="grp-analyst",
        )
    )

    with pytest.raises(IntegrityError, match="FOREIGN KEY constraint failed"):
        session.flush()


def test_case_assignee_must_belong_to_the_same_tenant(session: Session, seed: Seed) -> None:
    case = session.get(Case, seed.case_id)
    assert case is not None
    case.assignee_id = seed.other_tenant_user_id

    with pytest.raises(IntegrityError, match="FOREIGN KEY constraint failed"):
        session.flush()


def test_account_assignment_needs_exactly_one_grantee(session: Session, seed: Seed) -> None:
    team = Team(id=uuid.uuid4(), tenant_id=seed.tenant_id, name="Team Alpha")
    session.add(team)
    session.flush()

    both = AccountAssignment(
        id=uuid.uuid4(),
        tenant_id=seed.tenant_id,
        account_id=seed.account_id,
        user_id=seed.author_id,
        team_id=team.id,
    )
    session.add(both)
    with pytest.raises(IntegrityError, match="ck_account_assignment_one_grantee"):
        session.flush()
    session.rollback()

    neither = AccountAssignment(
        id=uuid.uuid4(), tenant_id=seed.tenant_id, account_id=seed.account_id
    )
    session.add(neither)
    with pytest.raises(IntegrityError, match="ck_account_assignment_one_grantee"):
        session.flush()


def test_one_filing_record_per_draft(session: Session, seed: Seed) -> None:
    version = _version(session, seed)
    approval = Approval(
        id=uuid.uuid4(),
        tenant_id=seed.tenant_id,
        sar_draft_id=seed.draft_id,
        sar_version_id=version.id,
        author_id=seed.author_id,
        approver_id=seed.approver_id,
        decision="approved",
        decided_at=T0,
    )
    session.add(approval)
    session.flush()

    for _ in range(2):
        session.add(
            FilingRecord(
                id=uuid.uuid4(),
                tenant_id=seed.tenant_id,
                sar_draft_id=seed.draft_id,
                sar_version_id=version.id,
                approval_id=approval.id,
                recorded_by_id=seed.approver_id,
                version_hash=version.content_hash,
                recorded_at=T0,
            )
        )
    with pytest.raises(IntegrityError, match=r"uq_filing_record_draft|UNIQUE constraint failed"):
        session.flush()


def test_filing_record_has_no_transmission_column(sqlite_engine: Engine) -> None:
    columns = {column["name"] for column in inspect(sqlite_engine).get_columns("filing_record")}

    assert columns == {
        "id",
        "tenant_id",
        "sar_draft_id",
        "sar_version_id",
        "approval_id",
        "recorded_by_id",
        "version_hash",
        "recorded_at",
    }


def test_sar_version_content_cannot_be_updated(session: Session, seed: Seed) -> None:
    version = _version(session, seed)
    session.commit()

    with pytest.raises(DBAPIError, match="sar_version is append-only"):
        session.execute(
            SarVersion.__table__.update()
            .where(SarVersion.id == version.id)
            .values(content="Altered text.")
        )
    session.rollback()


def test_sar_version_cannot_be_deleted(session: Session, seed: Seed) -> None:
    version = _version(session, seed)
    session.commit()

    with pytest.raises(DBAPIError, match="sar_version is append-only"):
        session.execute(SarVersion.__table__.delete().where(SarVersion.id == version.id))
    session.rollback()


def test_sar_version_stores_sha256_of_content(session: Session, seed: Seed) -> None:
    version = _version(session, seed, content="Synthetic narrative for hashing.")

    assert version.content_hash == content_hash("Synthetic narrative for hashing.")
    assert len(version.content_hash) == 64


def test_versions_are_numbered_per_draft(session: Session, seed: Seed) -> None:
    first = _version(session, seed, content="First.")
    second = _version(session, seed, content="Second.")

    assert (first.version_no, second.version_no) == (1, 2)


def test_draft_created_by_service_is_hitl_required(session: Session, seed: Seed) -> None:
    draft = create_draft(
        session,
        tenant_id=seed.tenant_id,
        case_id=seed.case_id,
        author_id=seed.author_id,
        audit=AuditWriter(session),
    )

    assert draft.requires_compliance_hitl is True


def test_audit_sequence_is_unique_per_tenant(session: Session, seed: Seed) -> None:
    session.add(_event(seed.tenant_id, sequence_no=1, prev="0" * 64, hash_value=HASH))
    session.flush()
    session.add(_event(seed.tenant_id, sequence_no=1, prev="0" * 64, hash_value=HASH))

    with pytest.raises(IntegrityError, match=r"uq_audit_event_tenant_sequence|UNIQUE constraint"):
        session.flush()


def test_audit_sequence_may_repeat_across_tenants(session: Session, seed: Seed) -> None:
    session.add(_event(seed.tenant_id, sequence_no=1, prev="0" * 64, hash_value=HASH))
    session.add(_event(seed.other_tenant_id, sequence_no=1, prev="0" * 64, hash_value=HASH))

    session.flush()


def test_audit_sequence_must_be_positive(session: Session, seed: Seed) -> None:
    session.add(_event(seed.tenant_id, sequence_no=0, prev="0" * 64, hash_value=HASH))

    with pytest.raises(IntegrityError, match="ck_audit_event_sequence_positive"):
        session.flush()


def _event(tenant_id: uuid.UUID, *, sequence_no: int, prev: str, hash_value: str) -> AuditEvent:
    return AuditEvent(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        sequence_no=sequence_no,
        event_type="test.event",
        occurred_at=T0,
        prev_hash=prev,
        hash=hash_value,
    )
