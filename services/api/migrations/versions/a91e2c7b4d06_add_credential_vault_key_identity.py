"""add credential vault key identities and versioned envelopes

Revision ID: a91e2c7b4d06
Revises: f2c8a1d4e705
Create Date: 2026-08-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a91e2c7b4d06"
down_revision: str | Sequence[str] | None = "f2c8a1d4e705"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LEGACY_KEY_ID = "legacy-pandary-secret-v1"


def _upgrade_table(table: str, constraint: str) -> None:
    op.add_column(table, sa.Column("credential_key_id", sa.String(length=64), nullable=True))
    op.add_column(table, sa.Column("credential_envelope_version", sa.Integer(), nullable=True))
    op.execute(
        sa.text(
            f"""
            UPDATE {table}
            SET credential_key_version = COALESCE(credential_key_version, 1),
                credential_key_id = :legacy_key_id,
                credential_envelope_version = COALESCE(credential_key_version, 1)
            WHERE credential_ciphertext IS NOT NULL
            """
        ).bindparams(legacy_key_id=LEGACY_KEY_ID)
    )
    op.create_check_constraint(
        constraint,
        table,
        "(credential_ciphertext IS NULL AND credential_key_version IS NULL "
        "AND credential_key_id IS NULL AND credential_envelope_version IS NULL) OR "
        "(credential_ciphertext IS NOT NULL AND credential_key_version IS NOT NULL "
        "AND credential_key_id IS NOT NULL AND credential_envelope_version IN (1, 2) "
        "AND credential_key_version = credential_envelope_version)",
    )


def upgrade() -> None:
    _upgrade_table("provider_connections", "ck_provider_connections_credential_envelope")
    _upgrade_table("tool_connections", "ck_tool_connections_credential_envelope")


def downgrade() -> None:
    for table, constraint in (
        ("tool_connections", "ck_tool_connections_credential_envelope"),
        ("provider_connections", "ck_provider_connections_credential_envelope"),
    ):
        op.drop_constraint(constraint, table, type_="check")
        op.drop_column(table, "credential_envelope_version")
        op.drop_column(table, "credential_key_id")
