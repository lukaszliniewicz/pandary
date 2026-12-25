"""add immutable multi-item evidence and lineage

Revision ID: e1b7c9d3f402
Revises: d8f2a4c6e901
Create Date: 2026-08-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "e1b7c9d3f402"
down_revision: str | Sequence[str] | None = "d8f2a4c6e901"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "node_lineage_events",
        sa.Column("operation_id", sa.UUID(), nullable=False),
        sa.Column("event_type", sa.String(length=16), nullable=False),
        sa.Column("actor_account_id", sa.UUID(), nullable=False),
        sa.Column("device_id", sa.UUID(), nullable=True),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "detail",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "event_type IN ('split', 'merge')",
            name="ck_node_lineage_events_node_lineage_event_type",
        ),
        sa.ForeignKeyConstraint(
            ["actor_account_id"],
            ["accounts.id"],
            name="fk_node_lineage_events_actor_account_id_accounts",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["devices.id"],
            name="fk_node_lineage_events_device_id_devices",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_node_lineage_events_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_node_lineage_events"),
        sa.UniqueConstraint(
            "workspace_id",
            "id",
            name="uq_node_lineage_events_workspace_id_id",
        ),
        sa.UniqueConstraint(
            "workspace_id",
            "operation_id",
            name="uq_node_lineage_events_workspace_id_operation_id",
        ),
    )
    op.create_index(
        "ix_node_lineage_events_workspace_occurred",
        "node_lineage_events",
        ["workspace_id", "occurred_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_node_lineage_events_workspace_id"),
        "node_lineage_events",
        ["workspace_id"],
        unique=False,
    )

    op.create_table(
        "node_decomposition_proposals",
        sa.Column("node_id", sa.UUID(), nullable=False),
        sa.Column("evidence_observation_id", sa.UUID(), nullable=False),
        sa.Column("stage_run_id", sa.UUID(), nullable=True),
        sa.Column("items", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("confidence", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("source_kind", sa.String(length=32), nullable=False),
        sa.Column("review_state", sa.String(length=20), nullable=False),
        sa.Column(
            "validation_report",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("supersedes_id", sa.UUID(), nullable=True),
        sa.Column("is_current", sa.Boolean(), server_default=sa.text("true"), nullable=False),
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
        sa.CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name="ck_node_decomposition_proposals_confidence",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(items) = 'array' AND jsonb_array_length(items) BETWEEN 2 AND 50",
            name="ck_node_decomposition_proposals_item_count",
        ),
        sa.CheckConstraint(
            "review_state IN ('proposed', 'accepted', 'edited', 'rejected', 'superseded')",
            name="ck_node_decomposition_proposals_review_state",
        ),
        sa.ForeignKeyConstraint(
            ["stage_run_id"],
            ["stage_runs.id"],
            name="fk_ndp_stage_run",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["supersedes_id"],
            ["node_decomposition_proposals.id"],
            name="fk_ndp_supersedes",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "evidence_observation_id"],
            ["observations.workspace_id", "observations.id"],
            name="fk_ndp_workspace_observation",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "node_id"],
            ["nodes.workspace_id", "nodes.id"],
            name="fk_ndp_workspace_node",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_node_decomposition_proposals_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_node_decomposition_proposals"),
    )
    op.create_index(
        op.f("ix_node_decomposition_proposals_workspace_id"),
        "node_decomposition_proposals",
        ["workspace_id"],
        unique=False,
    )
    op.create_index(
        "uq_node_decomposition_current",
        "node_decomposition_proposals",
        ["node_id", "evidence_observation_id"],
        unique=True,
        postgresql_where=sa.text("is_current"),
    )

    op.create_table(
        "node_lineage_members",
        sa.Column("event_id", sa.UUID(), nullable=False),
        sa.Column("node_id", sa.UUID(), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column(
            "snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "position >= 0",
            name="ck_node_lineage_members_position",
        ),
        sa.CheckConstraint(
            "role IN ('source', 'target', 'result')",
            name="ck_node_lineage_members_role",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "event_id"],
            ["node_lineage_events.workspace_id", "node_lineage_events.id"],
            name="fk_nlm_workspace_event",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "node_id"],
            ["nodes.workspace_id", "nodes.id"],
            name="fk_nlm_workspace_node",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_node_lineage_members_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "event_id",
            "node_id",
            "role",
            name="pk_node_lineage_members",
        ),
        sa.UniqueConstraint(
            "event_id",
            "role",
            "position",
            name="uq_node_lineage_members_event_id_role_position",
        ),
    )
    op.create_index(
        "ix_node_lineage_members_node",
        "node_lineage_members",
        ["workspace_id", "node_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_node_lineage_members_workspace_id"),
        "node_lineage_members",
        ["workspace_id"],
        unique=False,
    )

    op.create_table(
        "observation_node_links",
        sa.Column("observation_id", sa.UUID(), nullable=False),
        sa.Column("node_id", sa.UUID(), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("source_kind", sa.String(length=16), nullable=False),
        sa.Column("lineage_event_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "role IN ('origin', 'split', 'merged', 'later')",
            name="ck_observation_node_links_role",
        ),
        sa.CheckConstraint(
            "source_kind IN ('capture', 'model', 'user', 'lineage')",
            name="ck_observation_node_links_source_kind",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "lineage_event_id"],
            ["node_lineage_events.workspace_id", "node_lineage_events.id"],
            name="fk_onl_workspace_event",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "node_id"],
            ["nodes.workspace_id", "nodes.id"],
            name="fk_onl_workspace_node",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "observation_id"],
            ["observations.workspace_id", "observations.id"],
            name="fk_onl_workspace_observation",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_observation_node_links_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "observation_id",
            "node_id",
            name="pk_observation_node_links",
        ),
    )
    op.create_index(
        "ix_observation_node_links_node",
        "observation_node_links",
        ["workspace_id", "node_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_observation_node_links_workspace_id"),
        "observation_node_links",
        ["workspace_id"],
        unique=False,
    )
    op.execute(
        sa.text(
            """
            INSERT INTO observation_node_links (
                workspace_id, observation_id, node_id, role, source_kind, created_at
            )
            SELECT workspace_id, id, node_id, 'origin', 'capture', received_at
            FROM observations
            WHERE node_id IS NOT NULL
            ON CONFLICT (observation_id, node_id) DO NOTHING
            """
        )
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_observation_node_links_workspace_id"),
        table_name="observation_node_links",
    )
    op.drop_index("ix_observation_node_links_node", table_name="observation_node_links")
    op.drop_table("observation_node_links")
    op.drop_index(
        op.f("ix_node_lineage_members_workspace_id"),
        table_name="node_lineage_members",
    )
    op.drop_index("ix_node_lineage_members_node", table_name="node_lineage_members")
    op.drop_table("node_lineage_members")
    op.drop_index(
        "uq_node_decomposition_current",
        table_name="node_decomposition_proposals",
    )
    op.drop_index(
        op.f("ix_node_decomposition_proposals_workspace_id"),
        table_name="node_decomposition_proposals",
    )
    op.drop_table("node_decomposition_proposals")
    op.drop_index(
        op.f("ix_node_lineage_events_workspace_id"),
        table_name="node_lineage_events",
    )
    op.drop_index(
        "ix_node_lineage_events_workspace_occurred",
        table_name="node_lineage_events",
    )
    op.drop_table("node_lineage_events")
