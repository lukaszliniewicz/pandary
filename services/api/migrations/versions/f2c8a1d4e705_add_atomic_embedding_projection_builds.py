"""add durable atomic embedding projection builds

Revision ID: f2c8a1d4e705
Revises: e1b7c9d3f402
Create Date: 2026-08-08
"""

import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f2c8a1d4e705"
down_revision: str | Sequence[str] | None = "e1b7c9d3f402"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _backfill_legacy_projection_builds(connection: sa.Connection) -> None:
    legacy_rows = connection.execute(
        sa.text(
            """
            SELECT revision.id,
                   revision.workspace_id,
                   revision.active_generation,
                   revision.activated_at,
                   revision.retired_at,
                   count(document.node_id) FILTER (
                       WHERE node.deleted_at IS NULL
                   ) AS expected_nodes
            FROM embedding_model_revisions AS revision
            LEFT JOIN catalogue_documents AS document
              ON document.workspace_id = revision.workspace_id
            LEFT JOIN nodes AS node
              ON node.workspace_id = document.workspace_id
             AND node.id = document.node_id
            WHERE revision.active_generation IS NOT NULL
            GROUP BY revision.id
            """
        )
    ).mappings()
    for row in legacy_rows:
        build_id = uuid.uuid4()
        expected_nodes = int(row["expected_nodes"] or 0)
        completed_at = row["retired_at"] or row["activated_at"]
        connection.execute(
            sa.text(
                """
                INSERT INTO embedding_projection_builds (
                    id, workspace_id, model_revision_id, generation, operation, status,
                    expected_nodes, completed_nodes, failed_nodes, progress_known, completed_at
                ) VALUES (
                    :id, :workspace_id, :model_revision_id, :generation, 'activate', :status,
                    :expected_nodes, 0, 0, false,
                    coalesce(:completed_at, CURRENT_TIMESTAMP)
                )
                """
            ),
            {
                "id": build_id,
                "workspace_id": row["workspace_id"],
                "model_revision_id": row["id"],
                "generation": row["active_generation"],
                "status": "retired" if row["retired_at"] is not None else "serving",
                "expected_nodes": expected_nodes,
                "completed_at": completed_at,
            },
        )
        if row["retired_at"] is not None:
            connection.execute(
                sa.text(
                    """
                    INSERT INTO outbox_events (
                        id, workspace_id, event_key, topic, aggregate_type,
                        aggregate_id, payload, state, priority, available_at
                    ) VALUES (
                        :event_id, :workspace_id, :event_key, 'embedding.gc',
                        'embedding_projection_build', :build_id,
                        jsonb_build_object('projection_build_id', CAST(:build_id AS text)),
                        'pending', 200,
                        coalesce(:completed_at, CURRENT_TIMESTAMP) + INTERVAL '24 hours'
                    )
                    ON CONFLICT (event_key) DO NOTHING
                    """
                ),
                {
                    "event_id": uuid.uuid4(),
                    "workspace_id": row["workspace_id"],
                    "event_key": f"embedding-gc:{build_id}",
                    "build_id": build_id,
                    "completed_at": completed_at,
                },
            )


def upgrade() -> None:
    # A nullable two-subject UNIQUE constraint does not prevent duplicate active rows
    # in PostgreSQL. Projection rows are rebuildable, so retain the newest preferred
    # row per generation/subject and enforce the actual idempotency keys explicitly.
    op.execute(
        """
        DELETE FROM embeddings
        WHERE id IN (
            SELECT id
            FROM (
                SELECT id,
                       row_number() OVER (
                           PARTITION BY model_revision_id, index_generation, node_id
                           ORDER BY is_active DESC, updated_at DESC, id DESC
                       ) AS position
                FROM embeddings
                WHERE node_id IS NOT NULL
            ) AS ranked
            WHERE position > 1
        )
        """
    )
    op.execute(
        """
        DELETE FROM embeddings
        WHERE id IN (
            SELECT id
            FROM (
                SELECT id,
                       row_number() OVER (
                           PARTITION BY model_revision_id, index_generation, media_asset_id
                           ORDER BY is_active DESC, updated_at DESC, id DESC
                       ) AS position
                FROM embeddings
                WHERE media_asset_id IS NOT NULL
            ) AS ranked
            WHERE position > 1
        )
        """
    )
    op.create_unique_constraint(
        "uq_embedding_model_revisions_workspace_id_id",
        "embedding_model_revisions",
        ["workspace_id", "id"],
    )
    op.drop_constraint(
        "fk_embeddings_model_revision_id_embedding_model_revisions",
        "embeddings",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_embeddings_node_id_nodes",
        "embeddings",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_embeddings_media_asset_id_media_assets",
        "embeddings",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "fk_embeddings_workspace_revision",
        "embeddings",
        "embedding_model_revisions",
        ["workspace_id", "model_revision_id"],
        ["workspace_id", "id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_embeddings_workspace_node",
        "embeddings",
        "nodes",
        ["workspace_id", "node_id"],
        ["workspace_id", "id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_embeddings_workspace_media",
        "embeddings",
        "media_assets",
        ["workspace_id", "media_asset_id"],
        ["workspace_id", "id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "uq_embeddings_node_generation_subject",
        "embeddings",
        ["model_revision_id", "index_generation", "node_id"],
        unique=True,
        postgresql_where=sa.text("node_id IS NOT NULL"),
    )
    op.create_index(
        "uq_embeddings_media_generation_subject",
        "embeddings",
        ["model_revision_id", "index_generation", "media_asset_id"],
        unique=True,
        postgresql_where=sa.text("media_asset_id IS NOT NULL"),
    )

    op.create_table(
        "embedding_projection_builds",
        sa.Column("model_revision_id", sa.UUID(), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("operation", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("expected_nodes", sa.Integer(), nullable=False),
        sa.Column("completed_nodes", sa.Integer(), nullable=False),
        sa.Column("failed_nodes", sa.Integer(), nullable=False),
        sa.Column("progress_known", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("purged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failure_detail", sa.Text(), nullable=True),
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
            "completed_nodes + failed_nodes <= expected_nodes",
            name=op.f("ck_embedding_projection_builds_embedding_build_accounting"),
        ),
        sa.CheckConstraint(
            "completed_nodes >= 0",
            name=op.f("ck_embedding_projection_builds_embedding_build_completed_nodes"),
        ),
        sa.CheckConstraint(
            "expected_nodes >= 0",
            name=op.f("ck_embedding_projection_builds_embedding_build_expected_nodes"),
        ),
        sa.CheckConstraint(
            "failed_nodes >= 0",
            name=op.f("ck_embedding_projection_builds_embedding_build_failed_nodes"),
        ),
        sa.CheckConstraint(
            "operation IN ('activate', 'rebuild')",
            name=op.f("ck_embedding_projection_builds_embedding_build_operation"),
        ),
        sa.CheckConstraint(
            "generation > 0",
            name=op.f("ck_embedding_projection_builds_embedding_build_positive_generation"),
        ),
        sa.CheckConstraint(
            "status IN ('building', 'serving', 'failed', 'retired', 'superseded')",
            name=op.f("ck_embedding_projection_builds_embedding_build_status"),
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "model_revision_id"],
            ["embedding_model_revisions.workspace_id", "embedding_model_revisions.id"],
            name="fk_embedding_projection_builds_workspace_revision",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_embedding_projection_builds_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_embedding_projection_builds")),
        sa.UniqueConstraint(
            "model_revision_id",
            "generation",
            name=op.f("uq_embedding_projection_builds_model_revision_id_generation"),
        ),
        sa.UniqueConstraint(
            "workspace_id",
            "id",
            name=op.f("uq_embedding_projection_builds_workspace_id_id"),
        ),
        sa.UniqueConstraint(
            "workspace_id",
            "generation",
            name=op.f("uq_embedding_projection_builds_workspace_id_generation"),
        ),
    )
    op.create_index(
        "ix_embedding_projection_builds_workspace_status",
        "embedding_projection_builds",
        ["workspace_id", "status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_embedding_projection_builds_workspace_id"),
        "embedding_projection_builds",
        ["workspace_id"],
        unique=False,
    )
    op.create_index(
        "uq_embedding_projection_builds_revision_building",
        "embedding_projection_builds",
        ["model_revision_id"],
        unique=True,
        postgresql_where=sa.text("status = 'building'"),
    )
    op.create_table(
        "embedding_projection_build_nodes",
        sa.Column("build_id", sa.UUID(), nullable=False),
        sa.Column("node_id", sa.UUID(), nullable=False),
        sa.Column("source_version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failure_detail", sa.Text(), nullable=True),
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
            "source_version > 0",
            name=op.f("ck_embedding_projection_build_nodes_embedding_build_node_source_version"),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'completed', 'failed')",
            name=op.f("ck_embedding_projection_build_nodes_embedding_build_node_status"),
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "build_id"],
            ["embedding_projection_builds.workspace_id", "embedding_projection_builds.id"],
            name="fk_embedding_projection_build_nodes_workspace_build",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "node_id"],
            ["nodes.workspace_id", "nodes.id"],
            name="fk_embedding_projection_build_nodes_workspace_node",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_embedding_projection_build_nodes_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_embedding_projection_build_nodes")),
        sa.UniqueConstraint(
            "build_id",
            "node_id",
            name=op.f("uq_embedding_projection_build_nodes_build_id_node_id"),
        ),
    )
    op.create_index(
        "ix_embedding_projection_build_nodes_build_status",
        "embedding_projection_build_nodes",
        ["build_id", "status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_embedding_projection_build_nodes_workspace_id"),
        "embedding_projection_build_nodes",
        ["workspace_id"],
        unique=False,
    )

    _backfill_legacy_projection_builds(op.get_bind())


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM outbox_events
        WHERE topic = 'embedding.gc'
          AND aggregate_type = 'embedding_projection_build'
          AND aggregate_id IN (SELECT id FROM embedding_projection_builds)
        """
    )
    op.drop_index(
        op.f("ix_embedding_projection_build_nodes_workspace_id"),
        table_name="embedding_projection_build_nodes",
    )
    op.drop_index(
        "ix_embedding_projection_build_nodes_build_status",
        table_name="embedding_projection_build_nodes",
    )
    op.drop_table("embedding_projection_build_nodes")
    op.drop_index(
        "uq_embedding_projection_builds_revision_building",
        table_name="embedding_projection_builds",
        postgresql_where=sa.text("status = 'building'"),
    )
    op.drop_index(
        op.f("ix_embedding_projection_builds_workspace_id"),
        table_name="embedding_projection_builds",
    )
    op.drop_index(
        "ix_embedding_projection_builds_workspace_status",
        table_name="embedding_projection_builds",
    )
    op.drop_table("embedding_projection_builds")
    op.drop_index(
        "uq_embeddings_media_generation_subject",
        table_name="embeddings",
        postgresql_where=sa.text("media_asset_id IS NOT NULL"),
    )
    op.drop_index(
        "uq_embeddings_node_generation_subject",
        table_name="embeddings",
        postgresql_where=sa.text("node_id IS NOT NULL"),
    )
    op.drop_constraint(
        "fk_embeddings_workspace_media",
        "embeddings",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_embeddings_workspace_node",
        "embeddings",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_embeddings_workspace_revision",
        "embeddings",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "fk_embeddings_media_asset_id_media_assets",
        "embeddings",
        "media_assets",
        ["media_asset_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_embeddings_node_id_nodes",
        "embeddings",
        "nodes",
        ["node_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_embeddings_model_revision_id_embedding_model_revisions",
        "embeddings",
        "embedding_model_revisions",
        ["model_revision_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.drop_constraint(
        "uq_embedding_model_revisions_workspace_id_id",
        "embedding_model_revisions",
        type_="unique",
    )
