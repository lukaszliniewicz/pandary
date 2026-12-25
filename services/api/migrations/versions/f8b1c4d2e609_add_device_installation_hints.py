"""add durable device installation hints

Revision ID: f8b1c4d2e609
Revises: c3e2a4b5d608
Create Date: 2026-08-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f8b1c4d2e609"
down_revision: str | Sequence[str] | None = "c3e2a4b5d608"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("devices", sa.Column("installation_hint", sa.UUID(), nullable=True))
    # Existing device IDs were client-provided installation IDs before canonical
    # IDs existed, so retain them as the durable hint mapping during the upgrade.
    op.execute("UPDATE devices SET installation_hint = id WHERE installation_hint IS NULL")
    op.alter_column("devices", "installation_hint", nullable=False)
    op.create_unique_constraint(
        op.f("uq_devices_workspace_id_account_id_installation_hint"),
        "devices",
        ["workspace_id", "account_id", "installation_hint"],
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("uq_devices_workspace_id_account_id_installation_hint"),
        "devices",
        type_="unique",
    )
    op.drop_column("devices", "installation_hint")
