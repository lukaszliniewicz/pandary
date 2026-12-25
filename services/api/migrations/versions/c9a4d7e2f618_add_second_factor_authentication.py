"""add optional second-factor authentication

Revision ID: c9a4d7e2f618
Revises: c4d7e9a1f3b5
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c9a4d7e2f618"
down_revision: str | Sequence[str] | None = "c4d7e9a1f3b5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "account_second_factors",
        sa.Column("account_id", sa.UUID(), nullable=False),
        sa.Column("credential_ciphertext", sa.LargeBinary(), nullable=True),
        sa.Column("credential_key_version", sa.Integer(), nullable=True),
        sa.Column("credential_key_id", sa.String(length=64), nullable=True),
        sa.Column("credential_envelope_version", sa.Integer(), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_step", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(credential_ciphertext IS NULL AND credential_key_version IS NULL "
            "AND credential_key_id IS NULL AND credential_envelope_version IS NULL) OR "
            "(credential_ciphertext IS NOT NULL AND credential_key_version IS NOT NULL "
            "AND credential_key_id IS NOT NULL AND credential_envelope_version IN (1, 2) "
            "AND credential_key_version = credential_envelope_version)",
            name="ck_account_second_factors_account_second_factor_credential_envelope",
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name="fk_account_second_factors_account_id_accounts",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("account_id", name="pk_account_second_factors"),
    )
    op.create_table(
        "account_recovery_codes",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("account_id", sa.UUID(), nullable=False),
        sa.Column("code_digest", sa.LargeBinary(), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name="fk_account_recovery_codes_account_id_accounts",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_account_recovery_codes"),
        sa.UniqueConstraint(
            "account_id",
            "code_digest",
            name="uq_account_recovery_codes_account_id_code_digest",
        ),
    )
    op.create_index(
        "ix_account_recovery_codes_account_id",
        "account_recovery_codes",
        ["account_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_account_recovery_codes_account_id",
        table_name="account_recovery_codes",
    )
    op.drop_table("account_recovery_codes")
    op.drop_table("account_second_factors")
