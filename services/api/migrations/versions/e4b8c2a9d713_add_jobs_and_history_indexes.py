"""add workspace jobs indexes and include rerun in the history index

Revision ID: e4b8c2a9d713
Revises: b7e4c2a9d815
Create Date: 2026-12-22

Plain CREATE INDEX relies on pandaryctl upgrade stopping the API and workers first.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "e4b8c2a9d713"
down_revision: str | Sequence[str] | None = "b7e4c2a9d815"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # GET /jobs counts each source by workspace and pages newest-first by
    # (created_at, id); these covering composites keep both paths off sequential
    # scans as the household's job history grows.
    op.execute(
        """
        CREATE INDEX ix_outbox_events_workspace_created_at
        ON outbox_events (workspace_id, created_at DESC, id DESC)
        """
    )
    op.execute(
        """
        CREATE INDEX ix_processing_runs_workspace_created_at
        ON processing_runs (workspace_id, created_at DESC, id DESC)
        """
    )
    # Per-node processing history includes rerun runs.  The old predicate excluded
    # them, so the planner could not use the index for that query at all.
    op.execute("DROP INDEX ix_processing_runs_focus_review_latest")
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
          AND input_manifest ->> 'source' IN ('ingestion', 'node_process', 'rerun')
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX ix_processing_runs_focus_review_latest")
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
    op.execute("DROP INDEX ix_processing_runs_workspace_created_at")
    op.execute("DROP INDEX ix_outbox_events_workspace_created_at")
