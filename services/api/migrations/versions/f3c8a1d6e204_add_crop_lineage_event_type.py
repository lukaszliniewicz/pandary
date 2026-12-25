"""allow crop lineage events

Revision ID: f3c8a1d6e204
Revises: a7d3e9c51f24
Create Date: 2026-12-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f3c8a1d6e204"
down_revision: str | Sequence[str] | None = "a7d3e9c51f24"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CONSTRAINT = "ck_node_lineage_events_node_lineage_event_type"
_TABLE = "node_lineage_events"


def upgrade() -> None:
    op.drop_constraint(_CONSTRAINT, _TABLE, type_="check")
    op.create_check_constraint(
        _CONSTRAINT,
        _TABLE,
        "event_type IN ('split', 'merge', 'crop')",
    )


def downgrade() -> None:
    crop_events = (
        op.get_bind()
        .execute(sa.text(f"SELECT count(*) FROM {_TABLE} WHERE event_type = 'crop'"))
        .scalar_one()
    )
    if crop_events:
        raise RuntimeError("Cannot remove crop lineage support while crop lineage events exist")
    op.drop_constraint(_CONSTRAINT, _TABLE, type_="check")
    op.create_check_constraint(
        _CONSTRAINT,
        _TABLE,
        "event_type IN ('split', 'merge')",
    )
