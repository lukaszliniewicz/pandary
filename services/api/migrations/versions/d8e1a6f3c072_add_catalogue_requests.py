"""Add requests: a capture that asks for something, and an assistant's plan for it.

Revision ID: d8e1a6f3c072
Revises: c5f8b2d4e917
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d8e1a6f3c072"
down_revision: str | Sequence[str] | None = "c5f8b2d4e917"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "catalogue_requests",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("node_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "observation_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("observations.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column(
            "asked_by_account_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("accounts.id"),
            nullable=False,
        ),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("plan", postgresql.JSONB(none_as_null=True)),
        sa.Column(
            "plan_node_ids",
            postgresql.ARRAY(postgresql.UUID(as_uuid=True)),
            nullable=False,
            server_default=sa.text("'{}'::uuid[]"),
        ),
        sa.Column("prepared_by", sa.String(160)),
        sa.Column("prepared_at", sa.DateTime(timezone=True)),
        sa.Column("feedback", sa.Text()),
        sa.Column(
            "answered_by_account_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("accounts.id"),
        ),
        sa.Column("answered_at", sa.DateTime(timezone=True)),
        sa.Column("undo", postgresql.JSONB(none_as_null=True)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "node_id"],
            ["nodes.workspace_id", "nodes.id"],
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("state IN ('waiting', 'ready', 'done')", name="catalogue_request_state"),
        sa.CheckConstraint(
            "(state = 'waiting') = (plan IS NULL)", name="catalogue_request_plan_once_prepared"
        ),
    )
    op.create_index("ix_catalogue_requests_workspace_id", "catalogue_requests", ["workspace_id"])
    op.create_index("ix_catalogue_requests_node", "catalogue_requests", ["workspace_id", "node_id"])
    op.create_index(
        "ix_catalogue_requests_open",
        "catalogue_requests",
        ["workspace_id", "created_at"],
        postgresql_where=sa.text("state <> 'done'"),
    )


def downgrade() -> None:
    op.drop_table("catalogue_requests")
