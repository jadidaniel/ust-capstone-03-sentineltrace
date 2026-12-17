"""Initial schema v1: identity, cases, sar and audit.

Revision ID: 0001
Revises:
Create Date: 2026-12-17
Reversible: yes

Scope: TECH_SPEC section 4 for identity, cases, sar and audit only. Ingestion, detection,
screening, kyc, admin and reporting tables come in later revisions.

Expand step only: this revision creates new tables and triggers and changes no existing
data (DEPLOYMENT section 4). Constraint names match the ORM models in each module.

Append-only: triggers refuse UPDATE, DELETE and TRUNCATE on audit_event (all dialects)
and UPDATE and DELETE on sar_version (all dialects). On PostgreSQL the trigger refuses
TRUNCATE too. Pass ``-x app_role=<name>`` to also revoke those privileges from the
application role on PostgreSQL.
"""

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLE_VALUES = (
    "analyst",
    "senior_investigator",
    "compliance_officer",
    "admin",
    "auditor",
    "platform_operator",
    "model_risk_validator",
)
CASE_STATE_VALUES = (
    "New",
    "Assigned",
    "Investigating",
    "Drafting",
    "Officer review",
    "Approved",
    "Filed (internal)",
    "Rejected",
    "Closed",
)
APPROVAL_DECISIONS = ("approved", "rejected")
_ROLE_NAME_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
_APPEND_ONLY_MESSAGE = "is append-only"


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN (" + ", ".join(f"'{value}'" for value in values) + ")"


def _uuid() -> sa.Uuid:
    return sa.Uuid(as_uuid=True)


def _now() -> sa.TextClause:
    return sa.text("CURRENT_TIMESTAMP")


def _tenant_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"], name=f"fk_{table}_tenant")


def _create_identity() -> None:
    op.create_table(
        "tenant",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("slug", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.PrimaryKeyConstraint("id", name="pk_tenant"),
        sa.UniqueConstraint("slug", name="uq_tenant_slug"),
    )
    op.create_table(
        "app_user",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("tenant_id", _uuid(), nullable=False),
        sa.Column("external_subject", sa.String(255), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.PrimaryKeyConstraint("id", name="pk_app_user"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_app_user_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "external_subject", name="uq_app_user_tenant_subject"),
        _tenant_fk("app_user"),
    )
    op.create_table(
        "team",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("tenant_id", _uuid(), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_team"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_team_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "name", name="uq_team_tenant_name"),
        _tenant_fk("team"),
    )
    op.create_table(
        "team_member",
        sa.Column("tenant_id", _uuid(), nullable=False),
        sa.Column("team_id", _uuid(), nullable=False),
        sa.Column("user_id", _uuid(), nullable=False),
        sa.PrimaryKeyConstraint("team_id", "user_id", name="pk_team_member"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "team_id"], ["team.tenant_id", "team.id"], name="fk_team_member_team"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "user_id"],
            ["app_user.tenant_id", "app_user.id"],
            name="fk_team_member_user",
        ),
        _tenant_fk("team_member"),
    )
    op.create_table(
        "role_assignment",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("tenant_id", _uuid(), nullable=False),
        sa.Column("user_id", _uuid(), nullable=False),
        sa.Column("role", sa.String(40), nullable=False),
        sa.Column("idp_group", sa.String(255), nullable=False),
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.PrimaryKeyConstraint("id", name="pk_role_assignment"),
        sa.CheckConstraint(_in("role", ROLE_VALUES), name="ck_role_assignment_role"),
        sa.UniqueConstraint("tenant_id", "user_id", "role", name="uq_role_assignment_user_role"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "user_id"],
            ["app_user.tenant_id", "app_user.id"],
            name="fk_role_assignment_user",
        ),
        _tenant_fk("role_assignment"),
    )
    op.create_table(
        "account_assignment",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("tenant_id", _uuid(), nullable=False),
        sa.Column("account_id", _uuid(), nullable=False),
        sa.Column("user_id", _uuid(), nullable=True),
        sa.Column("team_id", _uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.PrimaryKeyConstraint("id", name="pk_account_assignment"),
        sa.CheckConstraint(
            "(user_id IS NULL) <> (team_id IS NULL)", name="ck_account_assignment_one_grantee"
        ),
        sa.UniqueConstraint(
            "tenant_id", "account_id", "user_id", name="uq_account_assignment_user"
        ),
        sa.UniqueConstraint(
            "tenant_id", "account_id", "team_id", name="uq_account_assignment_team"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "user_id"],
            ["app_user.tenant_id", "app_user.id"],
            name="fk_account_assignment_user",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "team_id"],
            ["team.tenant_id", "team.id"],
            name="fk_account_assignment_team",
        ),
        _tenant_fk("account_assignment"),
    )


def _create_cases() -> None:
    op.create_table(
        "alert",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("tenant_id", _uuid(), nullable=False),
        sa.Column("account_id", _uuid(), nullable=False),
        sa.Column("rule_version_id", _uuid(), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.PrimaryKeyConstraint("id", name="pk_alert"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_alert_tenant_id_id"),
        _tenant_fk("alert"),
    )
    op.create_index("ix_alert_tenant_id_account_id", "alert", ["tenant_id", "account_id"])
    op.create_table(
        "case",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("tenant_id", _uuid(), nullable=False),
        sa.Column("alert_id", _uuid(), nullable=False),
        sa.Column("account_id", _uuid(), nullable=False),
        sa.Column("state", sa.String(32), nullable=False),
        sa.Column("assignee_id", _uuid(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.PrimaryKeyConstraint("id", name="pk_case"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_case_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "alert_id", name="uq_case_tenant_alert"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "alert_id"], ["alert.tenant_id", "alert.id"], name="fk_case_alert"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "assignee_id"],
            ["app_user.tenant_id", "app_user.id"],
            name="fk_case_assignee",
        ),
        sa.CheckConstraint(_in("state", CASE_STATE_VALUES), name="ck_case_state"),
        sa.CheckConstraint("version >= 1", name="ck_case_version_positive"),
        _tenant_fk("case"),
    )
    op.create_index("ix_case_tenant_id_account_id", "case", ["tenant_id", "account_id"])
    op.create_table(
        "case_transition",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("tenant_id", _uuid(), nullable=False),
        sa.Column("case_id", _uuid(), nullable=False),
        sa.Column("from_state", sa.String(32), nullable=True),
        sa.Column("to_state", sa.String(32), nullable=False),
        sa.Column("actor_id", _uuid(), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_case_transition"),
        sa.CheckConstraint(_in("to_state", CASE_STATE_VALUES), name="ck_case_transition_to"),
        sa.CheckConstraint(
            f"from_state IS NULL OR {_in('from_state', CASE_STATE_VALUES)}",
            name="ck_case_transition_from",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "case_id"], ["case.tenant_id", "case.id"], name="fk_case_transition_case"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "actor_id"],
            ["app_user.tenant_id", "app_user.id"],
            name="fk_case_transition_actor",
        ),
        _tenant_fk("case_transition"),
    )
    op.create_index(
        "ix_case_transition_case_id",
        "case_transition",
        ["tenant_id", "case_id", "occurred_at"],
    )
    op.create_table(
        "case_comment",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("tenant_id", _uuid(), nullable=False),
        sa.Column("case_id", _uuid(), nullable=False),
        sa.Column("author_id", _uuid(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.PrimaryKeyConstraint("id", name="pk_case_comment"),
        sa.CheckConstraint("length(body) > 0", name="ck_case_comment_body_not_empty"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "case_id"], ["case.tenant_id", "case.id"], name="fk_case_comment_case"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "author_id"],
            ["app_user.tenant_id", "app_user.id"],
            name="fk_case_comment_author",
        ),
        _tenant_fk("case_comment"),
    )


def _create_sar() -> None:
    op.create_table(
        "sar_draft",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("tenant_id", _uuid(), nullable=False),
        sa.Column("case_id", _uuid(), nullable=False),
        sa.Column("author_id", _uuid(), nullable=False),
        sa.Column(
            "requires_compliance_hitl", sa.Boolean(), nullable=False, server_default=sa.true()
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.PrimaryKeyConstraint("id", name="pk_sar_draft"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_sar_draft_tenant_id_id"),
        sa.CheckConstraint("requires_compliance_hitl = true", name="ck_sar_draft_hitl_required"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "case_id"], ["case.tenant_id", "case.id"], name="fk_sar_draft_case"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "author_id"],
            ["app_user.tenant_id", "app_user.id"],
            name="fk_sar_draft_author",
        ),
        _tenant_fk("sar_draft"),
    )
    op.create_table(
        "sar_version",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("tenant_id", _uuid(), nullable=False),
        sa.Column("sar_draft_id", _uuid(), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("author_id", _uuid(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.PrimaryKeyConstraint("id", name="pk_sar_version"),
        sa.UniqueConstraint("sar_draft_id", "version_no", name="uq_sar_version_draft_number"),
        sa.UniqueConstraint("sar_draft_id", "id", name="uq_sar_version_draft_id"),
        sa.UniqueConstraint(
            "sar_draft_id", "id", "author_id", name="uq_sar_version_draft_id_author"
        ),
        sa.CheckConstraint("version_no >= 1", name="ck_sar_version_number_positive"),
        sa.CheckConstraint("length(content_hash) = 64", name="ck_sar_version_hash_length"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "sar_draft_id"],
            ["sar_draft.tenant_id", "sar_draft.id"],
            name="fk_sar_version_draft",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "author_id"],
            ["app_user.tenant_id", "app_user.id"],
            name="fk_sar_version_author",
        ),
        _tenant_fk("sar_version"),
    )
    op.create_table(
        "approval",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("tenant_id", _uuid(), nullable=False),
        sa.Column("sar_draft_id", _uuid(), nullable=False),
        sa.Column("sar_version_id", _uuid(), nullable=False),
        sa.Column("author_id", _uuid(), nullable=False),
        sa.Column("approver_id", _uuid(), nullable=False),
        sa.Column("decision", sa.String(16), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_approval"),
        sa.UniqueConstraint(
            "id", "sar_draft_id", "sar_version_id", name="uq_approval_id_draft_version"
        ),
        sa.CheckConstraint("approver_id <> author_id", name="ck_approval_not_self"),
        sa.CheckConstraint(_in("decision", APPROVAL_DECISIONS), name="ck_approval_decision"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "sar_draft_id"],
            ["sar_draft.tenant_id", "sar_draft.id"],
            name="fk_approval_draft",
        ),
        sa.ForeignKeyConstraint(
            ["sar_draft_id", "sar_version_id", "author_id"],
            ["sar_version.sar_draft_id", "sar_version.id", "sar_version.author_id"],
            name="fk_approval_version",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "approver_id"],
            ["app_user.tenant_id", "app_user.id"],
            name="fk_approval_approver",
        ),
        _tenant_fk("approval"),
    )
    op.create_table(
        "filing_record",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("tenant_id", _uuid(), nullable=False),
        sa.Column("sar_draft_id", _uuid(), nullable=False),
        sa.Column("sar_version_id", _uuid(), nullable=False),
        sa.Column("approval_id", _uuid(), nullable=False),
        sa.Column("recorded_by_id", _uuid(), nullable=False),
        sa.Column("version_hash", sa.String(64), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_filing_record"),
        sa.UniqueConstraint("sar_draft_id", name="uq_filing_record_draft"),
        sa.CheckConstraint("length(version_hash) = 64", name="ck_filing_record_hash_length"),
        sa.ForeignKeyConstraint(
            ["sar_draft_id", "sar_version_id"],
            ["sar_version.sar_draft_id", "sar_version.id"],
            name="fk_filing_record_version",
        ),
        sa.ForeignKeyConstraint(
            ["approval_id", "sar_draft_id", "sar_version_id"],
            ["approval.id", "approval.sar_draft_id", "approval.sar_version_id"],
            name="fk_filing_record_approval",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "recorded_by_id"],
            ["app_user.tenant_id", "app_user.id"],
            name="fk_filing_record_recorded_by",
        ),
        _tenant_fk("filing_record"),
    )


def _create_audit() -> None:
    op.create_table(
        "audit_event",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("tenant_id", _uuid(), nullable=False),
        sa.Column("sequence_no", sa.BigInteger(), nullable=False),
        sa.Column("actor_id", _uuid(), nullable=True),
        sa.Column("case_id", _uuid(), nullable=True),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("payload_ref", sa.String(80), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("prev_hash", sa.String(64), nullable=False),
        sa.Column("hash", sa.String(64), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_audit_event"),
        sa.UniqueConstraint("tenant_id", "sequence_no", name="uq_audit_event_tenant_sequence"),
        sa.CheckConstraint("sequence_no >= 1", name="ck_audit_event_sequence_positive"),
        sa.CheckConstraint(
            "length(prev_hash) = 64 AND length(hash) = 64", name="ck_audit_event_hash_length"
        ),
        _tenant_fk("audit_event"),
    )
    op.create_index("ix_audit_event_tenant_case", "audit_event", ["tenant_id", "case_id"])


def _append_only_triggers(dialect: str) -> None:
    if dialect == "sqlite":
        # SQLite: one trigger per event; TRUNCATE does not exist (DELETE covers it).
        for table in ("audit_event", "sar_version"):
            for event in ("UPDATE", "DELETE"):
                op.execute(
                    sa.text(
                        f"CREATE TRIGGER {table}_no_{event.lower()} BEFORE {event} ON {table} "
                        f"BEGIN SELECT RAISE(ABORT, '{table} {_APPEND_ONLY_MESSAGE}'); END"
                    )
                )
        return

    if dialect == "postgresql":
        op.execute(
            sa.text(
                """
                CREATE OR REPLACE FUNCTION sentinel_reject_append_only_change()
                RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN
                    RAISE EXCEPTION USING
                        MESSAGE = TG_TABLE_NAME || ' is append-only',
                        ERRCODE = 'check_violation';
                    RETURN NULL;
                END;
                $$
                """
            )
        )
        for table in ("audit_event", "sar_version"):
            op.execute(
                sa.text(
                    f"CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON {table} "
                    "FOR EACH ROW EXECUTE FUNCTION sentinel_reject_append_only_change()"
                )
            )
            op.execute(
                sa.text(
                    f"CREATE TRIGGER {table}_no_truncate BEFORE TRUNCATE ON {table} "
                    "FOR EACH STATEMENT EXECUTE FUNCTION sentinel_reject_append_only_change()"
                )
            )


def _revoke_from_app_role(dialect: str) -> None:
    app_role = context.get_x_argument(as_dictionary=True).get("app_role")
    if not app_role or dialect != "postgresql":
        return
    if not _ROLE_NAME_RE.fullmatch(app_role):
        raise RuntimeError("the app_role argument must be a plain role name")
    op.execute(sa.text(f'REVOKE UPDATE, DELETE, TRUNCATE ON audit_event FROM "{app_role}"'))


def upgrade() -> None:
    dialect = op.get_bind().dialect.name
    _create_identity()
    _create_cases()
    _create_sar()
    _create_audit()
    _append_only_triggers(dialect)
    _revoke_from_app_role(dialect)


def downgrade() -> None:
    dialect = op.get_bind().dialect.name
    # Dropping a table drops its indexes and triggers. The PostgreSQL trigger function
    # goes last.
    op.drop_table("audit_event")
    op.drop_table("filing_record")
    op.drop_table("approval")
    op.drop_table("sar_version")
    op.drop_table("sar_draft")
    op.drop_table("case_comment")
    op.drop_table("case_transition")
    op.drop_table("case")
    op.drop_table("alert")
    op.drop_table("account_assignment")
    op.drop_table("role_assignment")
    op.drop_table("team_member")
    op.drop_table("team")
    op.drop_table("app_user")
    op.drop_table("tenant")
    if dialect == "postgresql":
        op.execute(sa.text("DROP FUNCTION IF EXISTS sentinel_reject_append_only_change()"))
