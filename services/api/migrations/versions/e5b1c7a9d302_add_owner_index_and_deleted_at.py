"""add one active owner per workspace and account deletion marker

Revision ID: e5b1c7a9d302
Revises: d8b1f6a3c920
Create Date: 2026-12-23
"""

import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e5b1c7a9d302"
down_revision: str | Sequence[str] | None = "d8b1f6a3c920"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _restore_deleted_markers() -> None:
    # Only an emptied account is inactive and carries its own id in its address.
    op.get_bind().execute(
        sa.text(
            "UPDATE accounts SET deleted_at = updated_at "
            "WHERE deleted_at IS NULL AND NOT is_active AND normalized_email ~ "
            "('^deleted-' || id::text || '(-[0-9a-f]{8})?@account[.]invalid$')"
        )
    )


def _adopt_acting_owners() -> None:
    """Name the one active owner where the named account has no active membership."""
    op.get_bind().execute(
        sa.text(
            "UPDATE workspaces AS w SET owner_account_id = acting.account_id "
            "FROM (SELECT workspace_id, min(account_id::text)::uuid AS account_id "
            "FROM workspace_members WHERE role = 'owner' AND revoked_at IS NULL "
            "GROUP BY workspace_id HAVING count(*) = 1) AS acting "
            "WHERE acting.workspace_id = w.id AND NOT EXISTS ("
            "SELECT 1 FROM workspace_members AS named "
            "WHERE named.workspace_id = w.id AND named.account_id = w.owner_account_id "
            "AND named.revoked_at IS NULL)"
        )
    )


def _repair_workspace_owners() -> None:
    connection = op.get_bind()
    workspaces = connection.execute(
        sa.text("SELECT id, owner_account_id, slug FROM workspaces ORDER BY id")
    ).all()
    for workspace in workspaces:
        owner = connection.execute(
            sa.text(
                "SELECT id, role, revoked_at FROM workspace_members "
                "WHERE workspace_id = :workspace_id AND account_id = :account_id"
            ),
            {
                "workspace_id": workspace.id,
                "account_id": workspace.owner_account_id,
            },
        ).one_or_none()
        if owner is None:
            owner_id = uuid.uuid7()
            connection.execute(
                sa.text(
                    "INSERT INTO workspace_members (id, workspace_id, account_id, role) "
                    "VALUES (:id, :workspace_id, :account_id, 'owner')"
                ),
                {
                    "id": owner_id,
                    "workspace_id": workspace.id,
                    "account_id": workspace.owner_account_id,
                },
            )
        else:
            owner_id = owner.id
            if owner.role != "owner" or owner.revoked_at is not None:
                connection.execute(
                    sa.text(
                        "UPDATE workspace_members "
                        "SET role = 'owner', revoked_at = NULL, version = version + 1 "
                        "WHERE id = :id"
                    ),
                    {"id": owner_id},
                )
        connection.execute(
            sa.text(
                "UPDATE workspace_members SET role = 'admin', version = version + 1 "
                "WHERE workspace_id = :workspace_id AND role = 'owner' AND id <> :owner_id"
            ),
            {"workspace_id": workspace.id, "owner_id": owner_id},
        )


def upgrade() -> None:
    op.add_column(
        "accounts",
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )
    _restore_deleted_markers()
    _adopt_acting_owners()
    _repair_workspace_owners()
    op.create_index(
        "uq_workspace_members_active_owner",
        "workspace_members",
        ["workspace_id"],
        unique=True,
        postgresql_where=sa.text("role = 'owner' AND revoked_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_workspace_members_active_owner", table_name="workspace_members")
    op.drop_column("accounts", "deleted_at")
