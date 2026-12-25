"""Add source-linked document revisions and the built-in Document kind.

Revision ID: a5d7e9c2b104
Revises: f4c8d1e7a203
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a5d7e9c2b104"
down_revision: str | Sequence[str] | None = "f4c8d1e7a203"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "document_revisions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("node_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("supersedes_id", postgresql.UUID(as_uuid=True)),
        sa.Column(
            "stage_run_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("stage_runs.id", ondelete="RESTRICT"),
        ),
        sa.Column(
            "processing_run_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("processing_runs.id", ondelete="RESTRICT"),
        ),
        sa.Column(
            "created_by_account_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("accounts.id", ondelete="SET NULL"),
        ),
        sa.Column("source_kind", sa.String(16), nullable=False),
        sa.Column("review_state", sa.String(16), nullable=False),
        sa.Column("is_current", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("completeness", sa.String(16), nullable=False),
        sa.Column("source_digest", sa.String(64), nullable=False),
        sa.Column("recipe", sa.String(160), nullable=False),
        sa.Column(
            "source_manifest",
            postgresql.JSONB(),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "metadata", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        sa.Column(
            "pages", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False
        ),
        sa.Column("plain_text", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "node_id"], ["nodes.workspace_id", "nodes.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "supersedes_id"],
            ["document_revisions.workspace_id", "document_revisions.id"],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("workspace_id", "id"),
        sa.UniqueConstraint(
            "workspace_id", "processing_run_id", name="uq_document_revision_processing_run"
        ),
        sa.CheckConstraint(
            "source_kind IN ('model', 'user')", name="document_revision_source_kind"
        ),
        sa.CheckConstraint(
            "review_state IN ('proposed', 'accepted', 'edited', 'rejected', 'superseded')",
            name="document_revision_review_state",
        ),
        sa.CheckConstraint(
            "completeness IN ('complete', 'partial')", name="document_revision_completeness"
        ),
        sa.CheckConstraint("length(source_digest) = 64", name="document_revision_source_digest"),
        sa.CheckConstraint(
            "(source_kind = 'model' AND processing_run_id IS NOT NULL "
            "AND stage_run_id IS NOT NULL AND created_by_account_id IS NULL "
            "AND review_state <> 'edited') OR "
            "(source_kind = 'user' AND processing_run_id IS NULL "
            "AND created_by_account_id IS NOT NULL AND review_state = 'edited')",
            name="document_revision_source_state",
        ),
        sa.CheckConstraint(
            "NOT is_current OR review_state IN ('proposed', 'accepted', 'edited')",
            name="document_revision_current_state",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(source_manifest) = 'array' AND "
            "jsonb_array_length(source_manifest) > 0 AND "
            "jsonb_typeof(pages) = 'array' AND jsonb_array_length(pages) > 0 "
            "AND jsonb_typeof(metadata) = 'object'",
            name="document_revision_json_shape",
        ),
        sa.CheckConstraint(
            "supersedes_id IS NULL OR supersedes_id <> id",
            name="document_revision_not_self_superseding",
        ),
    )
    op.create_index("ix_document_revisions_workspace_id", "document_revisions", ["workspace_id"])
    op.create_index(
        "uq_document_revision_current_node",
        "document_revisions",
        ["workspace_id", "node_id"],
        unique=True,
        postgresql_where=sa.text("is_current"),
    )
    op.create_index(
        "ix_document_revisions_node_history",
        "document_revisions",
        ["workspace_id", "node_id", sa.text("created_at DESC")],
    )
    op.create_index(
        "ix_document_revisions_pending",
        "document_revisions",
        ["workspace_id", "node_id"],
        postgresql_where=sa.text("review_state = 'proposed'"),
    )
    # Preserve a custom key if one already exists. Only missing workspaces receive
    # the protected system seed; future bootstrap owns new-workspace creation.
    op.execute("""
        INSERT INTO node_kinds (id, workspace_id, stable_key, display_name, icon,
            suggests_children, label_by_default, usually_portable, is_structural,
            is_system, version, sort_order, settings)
        SELECT gen_random_uuid(), workspace.id, 'document', 'Document', NULL,
            false, true, true, false, true, 1, 0, '{}'::jsonb
        FROM workspaces AS workspace
        WHERE NOT EXISTS (
            SELECT 1 FROM node_kinds AS kind
            WHERE kind.workspace_id = workspace.id AND kind.stable_key = 'document'
        )
    """)


def downgrade() -> None:
    # Hold this lock through the transactional DDL so a revision cannot arrive
    # between the retained-data check and the table drop.
    op.execute("LOCK TABLE document_revisions IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM document_revisions)")):
        raise RuntimeError(
            "Document revisions have retained data; downgrade requires a backup restore"
        )
    op.drop_index("ix_document_revisions_pending", table_name="document_revisions")
    op.drop_index("ix_document_revisions_node_history", table_name="document_revisions")
    op.drop_index("uq_document_revision_current_node", table_name="document_revisions")
    op.drop_index("ix_document_revisions_workspace_id", table_name="document_revisions")
    op.drop_table("document_revisions")
    # Keep Document kinds: a user may have attached nodes after this migration.
