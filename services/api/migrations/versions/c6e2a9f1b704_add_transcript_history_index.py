"""add bounded transcript history index

Revision ID: c6e2a9f1b704
Revises: b2f7c1d8e409
Create Date: 2026-08-13
"""

from collections.abc import Sequence

from alembic import op

revision: str = "c6e2a9f1b704"
down_revision: str | Sequence[str] | None = "b2f7c1d8e409"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Match the node-detail history query exactly: workspace/node scope, then a
    # deterministic newest-first window over JSON string transcriptions only.
    op.execute(
        """
        CREATE INDEX ix_node_field_transcript_history
        ON node_field_values (workspace_id, node_id, field_key, created_at DESC, id DESC)
        WHERE field_key = 'transcription' AND jsonb_typeof(value) = 'string'
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX ix_node_field_transcript_history")
