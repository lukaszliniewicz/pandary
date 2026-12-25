"""add enforceable provider budgets and invocation ledger

Revision ID: c7e5f1a9d204
Revises: b9d4e2f6a731
Create Date: 2026-08-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c7e5f1a9d204"
down_revision: str | Sequence[str] | None = "b9d4e2f6a731"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "provider_connections",
        sa.Column(
            "budget_policy",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    op.create_table(
        "provider_invocations",
        sa.Column("connection_id", sa.UUID(), nullable=False),
        sa.Column("endpoint_id", sa.UUID(), nullable=False),
        sa.Column("stage_run_id", sa.UUID(), nullable=True),
        sa.Column("purpose", sa.String(length=80), nullable=False),
        sa.Column("idempotency_key", sa.String(length=500), nullable=True),
        sa.Column("state", sa.String(length=24), nullable=False),
        sa.Column("reserved_input_tokens", sa.BigInteger(), nullable=False),
        sa.Column("reserved_output_tokens", sa.BigInteger(), nullable=False),
        sa.Column("reserved_total_tokens", sa.BigInteger(), nullable=False),
        sa.Column("actual_input_tokens", sa.BigInteger(), nullable=True),
        sa.Column("actual_output_tokens", sa.BigInteger(), nullable=True),
        sa.Column("actual_total_tokens", sa.BigInteger(), nullable=True),
        sa.Column("reserved_cost", sa.Numeric(precision=18, scale=8), nullable=True),
        sa.Column("actual_cost", sa.Numeric(precision=18, scale=8), nullable=True),
        sa.Column("accounted_cost", sa.Numeric(precision=18, scale=8), nullable=True),
        sa.Column("reserved_currency", sa.String(length=8), nullable=True),
        sa.Column("actual_currency", sa.String(length=8), nullable=True),
        sa.Column("accounted_currency", sa.String(length=8), nullable=True),
        sa.Column(
            "policy_snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "policy_decision",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "usage",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("failure_code", sa.String(length=120), nullable=True),
        sa.Column("failure_detail", sa.Text(), nullable=True),
        sa.Column("reserved_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "reserved_input_tokens >= 0 AND reserved_output_tokens >= 0 "
            "AND reserved_total_tokens >= 0",
            name="ck_provider_invocations_provider_invocation_reserved_tokens",
        ),
        sa.CheckConstraint(
            "state IN ('reserved', 'running', 'succeeded', 'failed', "
            "'outcome_unknown', 'denied', 'expired')",
            name="ck_provider_invocations_provider_invocation_state",
        ),
        sa.ForeignKeyConstraint(
            ["connection_id"],
            ["provider_connections.id"],
            name="fk_provider_invocations_connection_id_provider_connections",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["endpoint_id"],
            ["model_endpoints.id"],
            name="fk_provider_invocations_endpoint_id_model_endpoints",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["stage_run_id"],
            ["stage_runs.id"],
            name="fk_provider_invocations_stage_run_id_stage_runs",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_provider_invocations_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_provider_invocations"),
    )
    op.create_index(
        "ix_provider_invocations_connection_window",
        "provider_invocations",
        ["workspace_id", "connection_id", "reserved_at"],
        unique=False,
    )
    op.create_index(
        "ix_provider_invocations_endpoint_window",
        "provider_invocations",
        ["workspace_id", "endpoint_id", "reserved_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_provider_invocations_workspace_id"),
        "provider_invocations",
        ["workspace_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_provider_invocations_workspace_id"),
        table_name="provider_invocations",
    )
    op.drop_index(
        "ix_provider_invocations_endpoint_window",
        table_name="provider_invocations",
    )
    op.drop_index(
        "ix_provider_invocations_connection_window",
        table_name="provider_invocations",
    )
    op.drop_table("provider_invocations")
    op.drop_column("provider_connections", "budget_policy")
