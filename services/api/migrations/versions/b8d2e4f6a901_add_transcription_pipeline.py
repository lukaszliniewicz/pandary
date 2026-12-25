"""Add workspace ASR settings and durable transcription jobs."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "b8d2e4f6a901"
down_revision = "a7c8d9e0f123"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "transcription_settings",
        sa.Column(
            "workspace_id",
            sa.UUID(),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("mode", sa.String(16), nullable=False, server_default="off"),
        sa.Column("model_id", sa.String(500)),
        sa.Column(
            "provider_connection_id",
            sa.UUID(),
            sa.ForeignKey("provider_connections.id", ondelete="RESTRICT"),
        ),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.CheckConstraint("mode IN ('off', 'local', 'remote')", name="transcription_setting_mode"),
    )
    op.create_table(
        "transcription_jobs",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column(
            "workspace_id",
            sa.UUID(),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "node_id", sa.UUID(), sa.ForeignKey("nodes.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "observation_id",
            sa.UUID(),
            sa.ForeignKey("observations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "media_asset_id",
            sa.UUID(),
            sa.ForeignKey("media_assets.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("provider_mode", sa.String(16), nullable=False),
        sa.Column("model_id", sa.String(500), nullable=False),
        sa.Column(
            "provider_connection_id",
            sa.UUID(),
            sa.ForeignKey("provider_connections.id", ondelete="RESTRICT"),
        ),
        sa.Column("config_snapshot", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("state", sa.String(16), nullable=False, server_default="queued"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failure_code", sa.String(80)),
        sa.Column("transcript_text", sa.Text()),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint(
            "observation_id", "media_asset_id", name="uq_transcription_job_observation_asset"
        ),
        sa.CheckConstraint(
            "state IN ('queued', 'running', 'retry_wait', 'succeeded', 'failed')",
            name="transcription_job_state",
        ),
        sa.CheckConstraint("provider_mode IN ('local', 'remote')", name="transcription_job_mode"),
        sa.CheckConstraint("attempts >= 0", name="transcription_job_attempts"),
    )
    op.create_index("ix_transcription_jobs_workspace_id", "transcription_jobs", ["workspace_id"])
    op.create_index(
        "ix_transcription_jobs_workspace_recent",
        "transcription_jobs",
        ["workspace_id", "created_at"],
    )
    op.create_index(
        "ix_transcription_jobs_observation_state",
        "transcription_jobs",
        ["workspace_id", "observation_id", "state"],
    )


def downgrade() -> None:
    op.drop_table("transcription_jobs")
    op.drop_table("transcription_settings")
