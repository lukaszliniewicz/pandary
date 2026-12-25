"""add review-gated node reclassification sets

Revision ID: f4a7c6d9e812
Revises: e9f4a2c7b613
Create Date: 2026-08-12
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "f4a7c6d9e812"
down_revision: str | Sequence[str] | None = "e9f4a2c7b613"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "node_reclassification_sets",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("node_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_observation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_processing_run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("processing_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("profile_revision_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("requested_by_account_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("idempotency_key", sa.String(length=200), nullable=False),
        sa.Column("state", sa.String(length=16), server_default="generating", nullable=False),
        sa.Column("correction_note", sa.Text(), nullable=True),
        sa.Column(
            "evidence_manifest",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("baseline_node_version", sa.Integer(), nullable=False),
        sa.Column(
            "baseline_snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("baseline_digest", sa.String(length=64), nullable=False),
        sa.Column(
            "candidate_snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "validation_report",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("failure_code", sa.String(length=120), nullable=True),
        sa.Column("failure_detail", sa.Text(), nullable=True),
        sa.Column("resolved_by_account_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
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
        sa.CheckConstraint(
            "state IN ('generating', 'proposed', 'accepted', 'rejected', 'stale', 'failed')",
            name="node_reclassification_state",
        ),
        sa.CheckConstraint(
            "baseline_node_version > 0", name="node_reclassification_baseline_version"
        ),
        sa.CheckConstraint("version > 0", name="node_reclassification_positive_version"),
        sa.CheckConstraint(
            "correction_note IS NULL OR char_length(correction_note) <= 2000",
            name="node_reclassification_note_length",
        ),
        sa.CheckConstraint(
            "octet_length(baseline_digest) = 64",
            name="node_reclassification_baseline_digest_length",
        ),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["workspace_id", "node_id"],
            ["nodes.workspace_id", "nodes.id"],
            name="fk_nrs_workspace_node",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "source_observation_id"],
            ["observations.workspace_id", "observations.id"],
            name="fk_nrs_workspace_observation",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["source_processing_run_id"], ["processing_runs.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["processing_run_id"], ["processing_runs.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["profile_revision_id"], ["processing_profile_revisions.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["requested_by_account_id"], ["accounts.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["resolved_by_account_id"], ["accounts.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("workspace_id", "idempotency_key"),
        sa.UniqueConstraint("processing_run_id"),
    )
    op.create_index(
        "ix_node_reclassification_sets_workspace_id",
        "node_reclassification_sets",
        ["workspace_id"],
        unique=False,
    )
    op.create_index(
        "ix_node_reclassification_sets_workspace_node",
        "node_reclassification_sets",
        ["workspace_id", "node_id"],
        unique=False,
    )
    op.create_index(
        "uq_node_reclassification_generating",
        "node_reclassification_sets",
        ["workspace_id", "node_id"],
        unique=True,
        postgresql_where=sa.text("state = 'generating'"),
    )


def downgrade() -> None:
    op.drop_index("uq_node_reclassification_generating", table_name="node_reclassification_sets")
    op.drop_index(
        "ix_node_reclassification_sets_workspace_node", table_name="node_reclassification_sets"
    )
    op.drop_index(
        "ix_node_reclassification_sets_workspace_id", table_name="node_reclassification_sets"
    )
    op.drop_table("node_reclassification_sets")
