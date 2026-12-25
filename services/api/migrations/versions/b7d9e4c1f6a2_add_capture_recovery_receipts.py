"""add durable capture recovery receipts and media expectations

Revision ID: b7d9e4c1f6a2
Revises: f8b1c4d2e609
Create Date: 2026-08-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b7d9e4c1f6a2"
down_revision: str | Sequence[str] | None = "f8b1c4d2e609"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "capture_recovery_receipts",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("source_workspace_id", sa.UUID(), nullable=False),
        sa.Column("source_capture_id", sa.UUID(), nullable=False),
        sa.Column("manifest_digest", sa.String(length=64), nullable=False),
        sa.Column("request_digest", sa.String(length=64), nullable=False),
        sa.Column("target_batch_id", sa.UUID(), nullable=False),
        sa.Column("target_client_operation_id", sa.UUID(), nullable=False),
        sa.Column("target_entry_id", sa.UUID(), nullable=False),
        sa.Column("target_client_entry_id", sa.UUID(), nullable=False),
        sa.Column("target_node_id", sa.UUID(), nullable=False),
        sa.Column("target_observation_id", sa.UUID(), nullable=False),
        sa.Column("actor_account_id", sa.UUID(), nullable=False),
        sa.Column("device_id", sa.UUID(), nullable=True),
        sa.Column("expected_media_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("state", sa.String(length=16), nullable=False, server_default="accepted"),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "state IN ('accepted', 'completed')",
            name="ck_capture_recovery_receipts_capture_recovery_state",
        ),
        sa.CheckConstraint(
            "expected_media_count >= 0",
            name="ck_capture_recovery_receipts_capture_recovery_media_count",
        ),
        sa.CheckConstraint(
            "(state = 'accepted' AND completed_at IS NULL) OR "
            "(state = 'completed' AND completed_at IS NOT NULL)",
            name="ck_capture_recovery_receipts_capture_recovery_completion_fields",
        ),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["target_batch_id"], ["ingestion_batches.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["target_entry_id"], ["ingestion_entries.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["target_node_id"], ["nodes.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["target_observation_id"], ["observations.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["actor_account_id"], ["accounts.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["device_id"], ["devices.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("workspace_id", "id"),
        sa.UniqueConstraint(
            "workspace_id",
            "source_workspace_id",
            "source_capture_id",
            name="uq_capture_recovery_source",
        ),
        sa.UniqueConstraint(
            "workspace_id",
            "target_batch_id",
            name="uq_capture_recovery_target_batch",
        ),
        sa.UniqueConstraint(
            "workspace_id",
            "target_entry_id",
            name="uq_capture_recovery_target_entry",
        ),
    )
    op.create_table(
        "capture_recovery_media_expectations",
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("receipt_id", sa.UUID(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("client_upload_id", sa.UUID(), nullable=False),
        sa.Column("expected_sha256", sa.String(length=64), nullable=False),
        sa.Column("expected_size", sa.BigInteger(), nullable=False),
        sa.Column("mime_type", sa.String(length=255), nullable=False),
        sa.CheckConstraint(
            "position >= 0",
            name="ck_capture_recovery_media_expectations_capture_recovery_media_position",
        ),
        sa.CheckConstraint(
            "expected_size >= 0",
            name="ck_capture_recovery_media_expectations_capture_recovery_media_size",
        ),
        sa.CheckConstraint(
            "octet_length(expected_sha256) = 64",
            name="ck_capture_recovery_media_expectations_capture_recovery_media_sha256_length",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "receipt_id"],
            ["capture_recovery_receipts.workspace_id", "capture_recovery_receipts.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("receipt_id", "position"),
        sa.UniqueConstraint("receipt_id", "client_upload_id"),
    )
    op.create_index(
        "ix_capture_recovery_receipts_workspace_id",
        "capture_recovery_receipts",
        ["workspace_id"],
    )
    op.create_index(
        "ix_capture_recovery_workspace_state",
        "capture_recovery_receipts",
        ["workspace_id", "state"],
    )
    op.create_index(
        "ix_capture_recovery_media_expectations_upload",
        "capture_recovery_media_expectations",
        ["workspace_id", "client_upload_id"],
    )
    op.create_index(
        "ix_capture_recovery_media_expectations_workspace_id",
        "capture_recovery_media_expectations",
        ["workspace_id"],
    )


def downgrade() -> None:
    # Recovery receipts are the long-term replay boundary. A destructive
    # downgrade would make an old source capture replayable, so fail closed.
    op.execute(
        sa.text(
            "DO $$ BEGIN "
            "IF EXISTS (SELECT 1 FROM capture_recovery_receipts) THEN "
            "RAISE EXCEPTION 'refusing downgrade while capture recovery receipts exist'; "
            "END IF; END $$"
        )
    )
    op.drop_index(
        "ix_capture_recovery_media_expectations_upload",
        table_name="capture_recovery_media_expectations",
    )
    op.drop_index(
        "ix_capture_recovery_media_expectations_workspace_id",
        table_name="capture_recovery_media_expectations",
    )
    op.drop_index(
        "ix_capture_recovery_workspace_state",
        table_name="capture_recovery_receipts",
    )
    op.drop_index(
        "ix_capture_recovery_receipts_workspace_id",
        table_name="capture_recovery_receipts",
    )
    op.drop_table("capture_recovery_media_expectations")
    op.drop_table("capture_recovery_receipts")
