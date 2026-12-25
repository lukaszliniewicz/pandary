"""add snapshot identities and indexes for evidence-first Focus Review inbox

Revision ID: b2f7c1d8e409
Revises: a2c7e9f4b610
Create Date: 2026-08-13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b2f7c1d8e409"
down_revision: str | Sequence[str] | None = "a2c7e9f4b610"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Persist the full-width transaction identity at insertion.  These nullable
    # columns deliberately leave existing rows as NULL so legacy evidence remains
    # baseline-visible to every Focus snapshot; do not backfill with migration XIDs.
    op.add_column(
        "observations",
        sa.Column(
            "insert_xid",
            sa.String(length=20),
            nullable=True,
        ),
    )
    op.add_column(
        "observation_node_links",
        sa.Column(
            "insert_xid",
            sa.String(length=20),
            nullable=True,
        ),
    )
    for table_name in ("observations", "observation_node_links"):
        op.alter_column(
            table_name,
            "insert_xid",
            server_default=sa.text("pg_current_xact_id()::text"),
        )
    # The direct-observation arm of the deduplicated association query uses this
    # immutable FIFO tuple for both ordering and keyset continuation.
    op.execute(
        """
        CREATE INDEX ix_observations_focus_review_fifo
        ON observations (workspace_id, (COALESCE(captured_at, received_at)), node_id, id)
        WHERE node_id IS NOT NULL
        """
    )
    # The deferred filter first restricts a batch by its durable processing intent,
    # then joins its entry's precise node/observation association.
    op.execute(
        """
        CREATE INDEX ix_ingestion_batches_focus_review_deferred
        ON ingestion_batches (workspace_id, id)
        WHERE manifest ->> 'processing_intent' = 'none'
        """
    )
    op.create_index(
        "ix_ingestion_entries_focus_review_pair",
        "ingestion_entries",
        ["workspace_id", "node_id", "observation_id", "batch_id"],
        unique=False,
        postgresql_where=sa.text("node_id IS NOT NULL AND observation_id IS NOT NULL"),
    )
    # Run summaries are selected by the exact node/observation association and then
    # ranked newest-first.  Keep the input manifest itself out of the index.
    op.execute(
        """
        CREATE INDEX ix_processing_runs_focus_review_latest
        ON processing_runs (
            workspace_id,
            observation_id,
            (input_manifest ->> 'source'),
            (input_manifest ->> 'target_node_id'),
            created_at DESC,
            id DESC
        )
        WHERE observation_id IS NOT NULL
          AND input_manifest ->> 'source' IN ('ingestion', 'node_process')
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX ix_processing_runs_focus_review_latest")
    op.drop_index(
        "ix_ingestion_entries_focus_review_pair",
        table_name="ingestion_entries",
    )
    op.execute("DROP INDEX ix_ingestion_batches_focus_review_deferred")
    op.execute("DROP INDEX ix_observations_focus_review_fifo")
    op.drop_column("observation_node_links", "insert_xid")
    op.drop_column("observations", "insert_xid")
