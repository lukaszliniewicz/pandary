"""add durable outbox delivery attempts and retry generations

Revision ID: b9d4e2f6a731
Revises: a6c3e8f1b205
Create Date: 2026-08-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b9d4e2f6a731"
down_revision: str | Sequence[str] | None = "a6c3e8f1b205"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "outbox_events",
        sa.Column("retry_generation", sa.Integer(), server_default="0", nullable=False),
    )
    op.add_column(
        "outbox_events",
        sa.Column("current_delivery_attempt_id", sa.UUID(), nullable=True),
    )
    op.add_column(
        "outbox_events",
        sa.Column("last_error_code", sa.String(length=120), nullable=True),
    )
    op.create_check_constraint(
        "ck_outbox_events_outbox_retry_generation",
        "outbox_events",
        "retry_generation >= 0",
    )

    op.create_table(
        "outbox_delivery_attempts",
        sa.Column("outbox_event_id", sa.UUID(), nullable=False),
        sa.Column("retry_generation", sa.Integer(), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(length=20), nullable=False),
        sa.Column("failure_code", sa.String(length=120), nullable=True),
        sa.Column("failure_detail", sa.Text(), nullable=True),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "attempt_number > 0",
            name="ck_outbox_delivery_attempts_outbox_attempt_positive_number",
        ),
        sa.CheckConstraint(
            "retry_generation >= 0",
            name="ck_outbox_delivery_attempts_outbox_attempt_retry_generation",
        ),
        sa.CheckConstraint(
            "state IN ('claimed', 'published', 'running', 'succeeded', 'failed', "
            "'interrupted', 'superseded')",
            name="ck_outbox_delivery_attempts_outbox_attempt_state",
        ),
        sa.ForeignKeyConstraint(
            ["outbox_event_id"],
            ["outbox_events.id"],
            name="fk_outbox_delivery_attempts_outbox_event_id_outbox_events",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_outbox_delivery_attempts_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_outbox_delivery_attempts"),
        sa.UniqueConstraint(
            "outbox_event_id",
            "retry_generation",
            "attempt_number",
            name="uq_outbox_attempt_event_generation_number",
        ),
    )
    op.create_index(
        "ix_outbox_delivery_attempts_event",
        "outbox_delivery_attempts",
        ["workspace_id", "outbox_event_id", "retry_generation", "attempt_number"],
        unique=False,
    )
    op.create_index(
        op.f("ix_outbox_delivery_attempts_workspace_id"),
        "outbox_delivery_attempts",
        ["workspace_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_outbox_delivery_attempts_workspace_id"),
        table_name="outbox_delivery_attempts",
    )
    op.drop_index("ix_outbox_delivery_attempts_event", table_name="outbox_delivery_attempts")
    op.drop_table("outbox_delivery_attempts")
    op.drop_constraint(
        "ck_outbox_events_outbox_retry_generation",
        "outbox_events",
        type_="check",
    )
    op.drop_column("outbox_events", "last_error_code")
    op.drop_column("outbox_events", "current_delivery_attempt_id")
    op.drop_column("outbox_events", "retry_generation")
