"""add account owners and audit events

- accounts.owner_id: customer accounts must have an owner, system accounts must not.
- Closed accounts must hold exactly zero. Every posting changes a balance, so a
  closed account can never send or receive money again.
- Closing is final, and an account's type, currency and owner can't change after
  opening (that would move money or bypass the overdraft rule without a ledger entry).
- account_events: append-only audit trail of lifecycle changes (who, what, when, why).

Revision ID: 89776934b451
Revises: a8fefc1f4a21
Create Date: 2026-11-28 18:08:15.797451+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "89776934b451"
down_revision: str | Sequence[str] | None = "a8fefc1f4a21"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


ACCOUNT_LIFECYCLE_FUNCTION = """
CREATE FUNCTION account_guard_lifecycle() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.type IS DISTINCT FROM OLD.type
       OR NEW.currency IS DISTINCT FROM OLD.currency
       OR NEW.owner_id IS DISTINCT FROM OLD.owner_id THEN
        RAISE EXCEPTION 'account type, currency and owner cannot change after opening'
            USING ERRCODE = 'check_violation', CONSTRAINT = 'account_immutable_fields';
    END IF;
    IF OLD.status = 'closed' AND NEW.status <> 'closed' THEN
        RAISE EXCEPTION 'account % is closed; closing is final', OLD.id
            USING ERRCODE = 'check_violation', CONSTRAINT = 'account_closed_is_final';
    END IF;
    RETURN NEW;
END;
$$"""

AUDIT_APPEND_ONLY_FUNCTION = """
CREATE FUNCTION audit_forbid_modification() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% is an append-only audit log: % is not allowed', TG_TABLE_NAME, TG_OP
        USING ERRCODE = 'integrity_constraint_violation', CONSTRAINT = 'audit_log_append_only';
END;
$$"""

TRIGGERS = (
    """CREATE TRIGGER trg_accounts_guard_lifecycle
    BEFORE UPDATE ON accounts
    FOR EACH ROW EXECUTE FUNCTION account_guard_lifecycle()""",
    """CREATE TRIGGER trg_account_events_append_only
    BEFORE UPDATE OR DELETE ON account_events
    FOR EACH ROW EXECUTE FUNCTION audit_forbid_modification()""",
)


def upgrade() -> None:
    op.add_column("accounts", sa.Column("owner_id", sa.Uuid(), nullable=True))
    op.create_index(op.f("ix_accounts_owner_id"), "accounts", ["owner_id"], unique=False)
    op.create_foreign_key(
        op.f("fk_accounts_owner_id_users"), "accounts", "users", ["owner_id"], ["id"]
    )
    op.create_check_constraint(
        op.f("ck_accounts_owner_matches_type"),
        "accounts",
        "(type = 'customer') = (owner_id IS NOT NULL)",
    )
    op.create_check_constraint(
        op.f("ck_accounts_closed_with_zero_balance"),
        "accounts",
        "status <> 'closed' OR balance = 0",
    )

    op.create_table(
        "account_events",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column(
            "event_type",
            sa.Enum(
                "opened",
                "frozen",
                "unfrozen",
                "closed",
                name="account_event_type",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("reason", sa.String(length=255), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["account_id"], ["accounts.id"], name=op.f("fk_account_events_account_id_accounts")
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"], ["users.id"], name=op.f("fk_account_events_actor_id_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_account_events")),
    )
    op.create_index(
        op.f("ix_account_events_account_id_created_at"),
        "account_events",
        ["account_id", "created_at"],
        unique=False,
    )

    # asyncpg executes one statement per call.
    for statement in (ACCOUNT_LIFECYCLE_FUNCTION, AUDIT_APPEND_ONLY_FUNCTION, *TRIGGERS):
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_account_events_append_only ON account_events")
    op.execute("DROP TRIGGER IF EXISTS trg_accounts_guard_lifecycle ON accounts")
    op.execute("DROP FUNCTION IF EXISTS audit_forbid_modification()")
    op.execute("DROP FUNCTION IF EXISTS account_guard_lifecycle()")

    op.drop_index(op.f("ix_account_events_account_id_created_at"), table_name="account_events")
    op.drop_table("account_events")

    op.drop_constraint(op.f("ck_accounts_closed_with_zero_balance"), "accounts", type_="check")
    op.drop_constraint(op.f("ck_accounts_owner_matches_type"), "accounts", type_="check")
    op.drop_constraint(op.f("fk_accounts_owner_id_users"), "accounts", type_="foreignkey")
    op.drop_index(op.f("ix_accounts_owner_id"), table_name="accounts")
    op.drop_column("accounts", "owner_id")
