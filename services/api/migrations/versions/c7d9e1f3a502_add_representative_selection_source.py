"""Persist representative media selection provenance."""

import sqlalchemy as sa
from alembic import op

revision = "c7d9e1f3a502"
down_revision = "b8d2e4f6a901"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("nodes", sa.Column("representative_media_source", sa.String(length=16)))
    op.execute(
        sa.text(
            """
            UPDATE nodes
            SET representative_media_source = CASE
                WHEN EXISTS (
                    SELECT 1
                    FROM media_assets AS media
                    WHERE media.workspace_id = nodes.workspace_id
                      AND media.id = nodes.representative_media_id
                      AND media.original_asset_id IS NULL
                ) THEN 'manual'
                ELSE 'unknown'
            END
            WHERE representative_media_id IS NOT NULL
            """
        )
    )
    op.create_check_constraint(
        "node_representative_media_source",
        "nodes",
        "representative_media_source IS NULL OR "
        "(representative_media_source IN ('manual', 'automatic', 'unknown') "
        "AND representative_media_id IS NOT NULL)",
    )


def downgrade() -> None:
    op.drop_constraint("node_representative_media_source", "nodes", type_="check")
    op.drop_column("nodes", "representative_media_source")
