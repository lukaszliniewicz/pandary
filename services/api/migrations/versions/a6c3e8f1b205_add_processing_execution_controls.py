"""add durable processing cancellation commands and leases

Revision ID: a6c3e8f1b205
Revises: f31c0a9b7d42
Create Date: 2026-08-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a6c3e8f1b205"
down_revision: str | Sequence[str] | None = "f31c0a9b7d42"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "stage_runs",
        sa.Column(
            "retry_generation",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "ck_stage_runs_stage_run_retry_generation",
        "stage_runs",
        "retry_generation >= 0",
    )

    op.create_table(
        "processing_run_commands",
        sa.Column("processing_run_id", sa.UUID(), nullable=False),
        sa.Column("command_type", sa.String(length=24), nullable=False),
        sa.Column("requested_by_account_id", sa.UUID(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "command_type IN ('cancel')",
            name="ck_processing_run_commands_processing_run_command_type",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_processing_run_commands_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_processing_run_commands"),
        sa.UniqueConstraint(
            "workspace_id",
            "processing_run_id",
            "command_type",
            name="uq_run_commands_workspace_run_type",
        ),
    )
    op.create_index(
        "ix_processing_run_commands_run",
        "processing_run_commands",
        ["workspace_id", "processing_run_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_processing_run_commands_workspace_id"),
        "processing_run_commands",
        ["workspace_id"],
        unique=False,
    )

    op.create_table(
        "processing_run_leases",
        sa.Column("processing_run_id", sa.UUID(), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=False),
        sa.Column("acquired_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_processing_run_leases_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("processing_run_id", name="pk_processing_run_leases"),
    )
    op.create_index(
        "ix_processing_run_leases_expiry",
        "processing_run_leases",
        ["lease_until"],
        unique=False,
    )
    op.create_index(
        op.f("ix_processing_run_leases_workspace_id"),
        "processing_run_leases",
        ["workspace_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_processing_run_leases_workspace_id"),
        table_name="processing_run_leases",
    )
    op.drop_index("ix_processing_run_leases_expiry", table_name="processing_run_leases")
    op.drop_table("processing_run_leases")
    op.drop_index(
        op.f("ix_processing_run_commands_workspace_id"),
        table_name="processing_run_commands",
    )
    op.drop_index("ix_processing_run_commands_run", table_name="processing_run_commands")
    op.drop_table("processing_run_commands")
    op.drop_constraint(
        "ck_stage_runs_stage_run_retry_generation",
        "stage_runs",
        type_="check",
    )
    op.drop_column("stage_runs", "retry_generation")
