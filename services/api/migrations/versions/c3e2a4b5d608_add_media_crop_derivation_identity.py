"""add immutable media crop derivation identity

Revision ID: c3e2a4b5d608
Revises: a8d4f1c6e207
Create Date: 2026-08-14
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c3e2a4b5d608"
down_revision: str | Sequence[str] | None = "a8d4f1c6e207"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("media_assets", sa.Column("derivation_key", sa.String(length=240), nullable=True))
    # Original uploads retain their workspace-local SHA deduplication contract.
    # Derivatives can legitimately produce identical bytes for different approved
    # transforms, so their identity is the immutable derivation key instead.
    op.drop_constraint(
        "uq_media_assets_workspace_id_sha256",
        "media_assets",
        type_="unique",
    )
    # Different approved transforms can have byte-identical output.  Assets may
    # then intentionally share one immutable content-addressed object.
    op.drop_constraint("uq_media_assets_storage_key", "media_assets", type_="unique")
    op.create_index(
        "uq_media_assets_workspace_original_sha256",
        "media_assets",
        ["workspace_id", "sha256"],
        unique=True,
        postgresql_where=sa.text("original_asset_id IS NULL"),
    )
    op.create_index(
        "uq_media_assets_workspace_derivation_key",
        "media_assets",
        ["workspace_id", "derivation_key"],
        unique=True,
        postgresql_where=sa.text("derivation_key IS NOT NULL"),
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION pandary_guard_available_media() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.status = 'available' AND (
                NEW.workspace_id IS DISTINCT FROM OLD.workspace_id OR
                NEW.sha256 IS DISTINCT FROM OLD.sha256 OR
                NEW.storage_key IS DISTINCT FROM OLD.storage_key OR
                NEW.mime_type IS DISTINCT FROM OLD.mime_type OR
                NEW.byte_size IS DISTINCT FROM OLD.byte_size OR
                NEW.original_asset_id IS DISTINCT FROM OLD.original_asset_id OR
                NEW.derivation_key IS DISTINCT FROM OLD.derivation_key OR
                NEW.derivation IS DISTINCT FROM OLD.derivation
            ) THEN
                RAISE EXCEPTION 'available media content is immutable' USING ERRCODE = '55000';
            END IF;
            RETURN NEW;
        END;
        $$
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1
                FROM media_assets
                WHERE derivation_key IS NOT NULL
            ) THEN
                RAISE EXCEPTION
                    'cannot downgrade media crop derivation migration while crop derivatives exist'
                    USING ERRCODE = '55000';
            END IF;
        END;
        $$;
        """
    )
    op.drop_index("uq_media_assets_workspace_derivation_key", table_name="media_assets")
    op.drop_index("uq_media_assets_workspace_original_sha256", table_name="media_assets")
    op.create_unique_constraint(
        "uq_media_assets_workspace_id_sha256",
        "media_assets",
        ["workspace_id", "sha256"],
    )
    op.create_unique_constraint("uq_media_assets_storage_key", "media_assets", ["storage_key"])
    op.drop_column("media_assets", "derivation_key")
    op.execute(
        """
        CREATE OR REPLACE FUNCTION pandary_guard_available_media() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.status = 'available' AND (
                NEW.workspace_id IS DISTINCT FROM OLD.workspace_id OR
                NEW.sha256 IS DISTINCT FROM OLD.sha256 OR
                NEW.storage_key IS DISTINCT FROM OLD.storage_key OR
                NEW.mime_type IS DISTINCT FROM OLD.mime_type OR
                NEW.byte_size IS DISTINCT FROM OLD.byte_size OR
                NEW.original_asset_id IS DISTINCT FROM OLD.original_asset_id OR
                NEW.derivation IS DISTINCT FROM OLD.derivation
            ) THEN
                RAISE EXCEPTION 'available media content is immutable' USING ERRCODE = '55000';
            END IF;
            RETURN NEW;
        END;
        $$
        """
    )
