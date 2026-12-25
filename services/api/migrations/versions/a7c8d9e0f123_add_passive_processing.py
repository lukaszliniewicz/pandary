"""Add durable passive processing packets and endpoint-free profiles."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "a7c8d9e0f123"
down_revision = "f6b7c8d9e012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "processing_profile_revisions",
        sa.Column("execution_mode", sa.String(16), nullable=False, server_default="provider"),
    )
    op.create_check_constraint(
        "processing_profile_execution_mode",
        "processing_profile_revisions",
        "execution_mode IN ('provider', 'passive')",
    )
    op.alter_column("processing_stage_revisions", "role_revision_id", nullable=True)
    op.alter_column("stage_runs", "endpoint_id", nullable=True)
    op.drop_constraint(
        op.f("ck_processing_runs_processing_run_state"), "processing_runs", type_="check"
    )
    op.create_check_constraint(
        "processing_run_state",
        "processing_runs",
        "state IN ('pending', 'runnable', 'running', 'succeeded', 'partially_succeeded', 'retry_wait', 'waiting_external', 'needs_review', 'failed_permanent', 'cancelled', 'superseded')",
    )
    op.drop_constraint(op.f("ck_stage_runs_stage_run_state"), "stage_runs", type_="check")
    op.create_check_constraint(
        "stage_run_state",
        "stage_runs",
        "state IN ('pending', 'runnable', 'running', 'succeeded', 'partially_succeeded', 'retry_wait', 'waiting_external', 'needs_review', 'failed_permanent', 'cancelled', 'superseded')",
    )
    op.create_table(
        "passive_work_items",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column(
            "workspace_id",
            sa.UUID(),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "run_id",
            sa.UUID(),
            sa.ForeignKey("processing_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "stage_run_id",
            sa.UUID(),
            sa.ForeignKey("stage_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("state", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("packet", postgresql.JSONB(), nullable=False),
        sa.Column("result", postgresql.JSONB()),
        sa.Column("result_digest", sa.String(64)),
        sa.Column("claim_token", sa.UUID()),
        sa.Column(
            "claimed_by_account_id", sa.UUID(), sa.ForeignKey("accounts.id", ondelete="SET NULL")
        ),
        sa.Column("client_id", sa.String(160)),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("claim_attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("stage_run_id"),
        sa.CheckConstraint(
            "state IN ('pending', 'claimed', 'submitted', 'consumed')",
            name="passive_work_item_state",
        ),
        sa.CheckConstraint("claim_attempts >= 0", name="passive_work_item_claim_attempts"),
    )
    op.create_index(
        "ix_passive_work_items_claim",
        "passive_work_items",
        ["workspace_id", "state", "lease_until", "created_at"],
    )
    op.create_index("ix_passive_work_items_run", "passive_work_items", ["workspace_id", "run_id"])
    op.create_index("ix_passive_work_items_workspace_id", "passive_work_items", ["workspace_id"])


def downgrade() -> None:
    # Refuse to discard queued work or endpoint-free historical evidence.
    connection = op.get_bind()
    if connection.execute(
        sa.text(
            "SELECT EXISTS(SELECT 1 FROM passive_work_items) OR EXISTS(SELECT 1 FROM processing_profile_revisions WHERE execution_mode = 'passive')"
        )
    ).scalar():
        raise RuntimeError("Cannot downgrade while passive profiles or work exist")
    op.drop_table("passive_work_items")
    op.alter_column("stage_runs", "endpoint_id", nullable=False)
    op.alter_column("processing_stage_revisions", "role_revision_id", nullable=False)
    op.drop_constraint(
        op.f("ck_processing_profile_revisions_processing_profile_execution_mode"),
        "processing_profile_revisions",
        type_="check",
    )
    op.drop_column("processing_profile_revisions", "execution_mode")
    op.drop_constraint(
        op.f("ck_processing_runs_processing_run_state"), "processing_runs", type_="check"
    )
    op.create_check_constraint(
        "processing_run_state",
        "processing_runs",
        "state IN ('pending', 'runnable', 'running', 'succeeded', 'partially_succeeded', 'retry_wait', 'needs_review', 'failed_permanent', 'cancelled', 'superseded')",
    )
    op.drop_constraint(op.f("ck_stage_runs_stage_run_state"), "stage_runs", type_="check")
    op.create_check_constraint(
        "stage_run_state",
        "stage_runs",
        "state IN ('pending', 'runnable', 'running', 'succeeded', 'partially_succeeded', 'retry_wait', 'needs_review', 'failed_permanent', 'cancelled', 'superseded')",
    )
