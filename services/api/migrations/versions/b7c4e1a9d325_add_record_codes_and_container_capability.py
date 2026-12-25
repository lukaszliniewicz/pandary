"""add record codes, code settings and the per-record container capability

A code belongs to the record, not to a printed label.  Retired rows are retained
so a former code keeps resolving to its record and can never be reused, while a
counter per workspace prefix allocates numbers without a lost-update race.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b7c4e1a9d325"
down_revision: str | Sequence[str] | None = "e2b9f4c6a718"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "nodes",
        sa.Column(
            "holds_items",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.create_table(
        "node_codes",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("node_id", sa.UUID(), nullable=False),
        sa.Column("code", sa.String(length=40), nullable=False),
        sa.Column("code_key", sa.String(length=160), nullable=False),
        sa.Column("state", sa.String(length=16), server_default="current", nullable=False),
        sa.Column("strategy", sa.String(length=16), nullable=False),
        sa.Column("prefix_key", sa.String(length=40), nullable=True),
        sa.Column("number", sa.Integer(), nullable=True),
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("assigned_by_account_id", sa.UUID(), nullable=True),
        sa.Column("operation_id", sa.UUID(), nullable=True),
        sa.CheckConstraint(
            "state IN ('current', 'retired')",
            name="ck_node_codes_node_code_state",
        ),
        sa.CheckConstraint(
            "strategy IN ('number', 'prefixed', 'custom')",
            name="ck_node_codes_node_code_strategy",
        ),
        sa.CheckConstraint(
            "(state = 'current' AND retired_at IS NULL) OR "
            "(state = 'retired' AND retired_at IS NOT NULL)",
            name="ck_node_codes_node_code_retirement",
        ),
        sa.ForeignKeyConstraint(
            ["assigned_by_account_id"],
            ["accounts.id"],
            name="fk_node_codes_assigned_by_account_id_accounts",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_node_codes_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "node_id"],
            ["nodes.workspace_id", "nodes.id"],
            name="fk_node_codes_workspace_id_node_id_nodes",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_node_codes"),
        sa.UniqueConstraint(
            "workspace_id",
            "code_key",
            name="uq_node_codes_workspace_id_code_key",
        ),
    )
    op.create_index(
        "ix_node_codes_workspace_id",
        "node_codes",
        ["workspace_id"],
        unique=False,
    )
    op.create_index(
        "ix_node_codes_workspace_node",
        "node_codes",
        ["workspace_id", "node_id"],
        unique=False,
    )
    op.create_index(
        "uq_node_codes_current_node",
        "node_codes",
        ["workspace_id", "node_id"],
        unique=True,
        postgresql_where=sa.text("state = 'current'"),
    )
    op.create_table(
        "record_code_settings",
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column(
            "default_style",
            sa.String(length=16),
            server_default="number",
            nullable=False,
        ),
        sa.Column(
            "auto_assign_containers",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.CheckConstraint(
            "default_style IN ('number', 'prefixed')",
            name="ck_record_code_settings_default_style",
        ),
        sa.CheckConstraint(
            "version > 0",
            name="ck_record_code_settings_positive_version",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_record_code_settings_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("workspace_id", name="pk_record_code_settings"),
    )
    op.create_table(
        "record_code_counters",
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("prefix_key", sa.String(length=40), nullable=False),
        sa.Column("next_value", sa.Integer(), server_default="1", nullable=False),
        sa.CheckConstraint(
            "next_value > 0",
            name="ck_record_code_counters_positive_next_value",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_record_code_counters_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "workspace_id",
            "prefix_key",
            name="pk_record_code_counters",
        ),
    )


def downgrade() -> None:
    op.drop_table("record_code_counters")
    op.drop_table("record_code_settings")
    op.drop_index("uq_node_codes_current_node", table_name="node_codes")
    op.drop_index("ix_node_codes_workspace_node", table_name="node_codes")
    op.drop_index("ix_node_codes_workspace_id", table_name="node_codes")
    op.drop_table("node_codes")
    op.drop_column("nodes", "holds_items")
