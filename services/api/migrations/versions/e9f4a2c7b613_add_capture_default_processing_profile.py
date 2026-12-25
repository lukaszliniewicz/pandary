"""add workspace capture-default processing profile

Revision ID: e9f4a2c7b613
Revises: c5e3f2a9b618
Create Date: 2026-08-12
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e9f4a2c7b613"
down_revision: str | Sequence[str] | None = "c5e3f2a9b618"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "processing_profiles",
        sa.Column("is_capture_default", sa.Boolean(), server_default="false", nullable=False),
    )
    # Historic workspaces can have several active profiles. Prefer their explicit
    # conventional fast_capture profile; otherwise choose the earliest-created active
    # profile (with ID as a stable tie-breaker) so every backfill is deterministic.
    op.execute(
        """
        WITH ranked_active_profiles AS (
            SELECT
                profile.id,
                row_number() OVER (
                    PARTITION BY profile.workspace_id
                    ORDER BY
                        CASE WHEN profile.stable_key = 'fast_capture' THEN 0 ELSE 1 END,
                        profile.created_at,
                        profile.id
                ) AS position
            FROM processing_profiles AS profile
            WHERE EXISTS (
                SELECT 1
                FROM processing_profile_revisions AS revision
                WHERE revision.workspace_id = profile.workspace_id
                  AND revision.profile_id = profile.id
                  AND revision.lifecycle_state = 'active'
            )
        )
        UPDATE processing_profiles AS profile
        SET is_capture_default = true
        FROM ranked_active_profiles AS ranked
        WHERE ranked.id = profile.id
          AND ranked.position = 1
        """
    )
    op.create_index(
        "uq_processing_profiles_workspace_capture_default",
        "processing_profiles",
        ["workspace_id"],
        unique=True,
        postgresql_where=sa.text("is_capture_default"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_processing_profiles_workspace_capture_default", table_name="processing_profiles"
    )
    op.drop_column("processing_profiles", "is_capture_default")
