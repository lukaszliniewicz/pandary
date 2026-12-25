"""add indexes for the distinct review-record count

Revision ID: d1e6c8a7b495
Revises: e3c1a5f7b902
Create Date: 2026-08-12
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d1e6c8a7b495"
down_revision: str | Sequence[str] | None = "e3c1a5f7b902"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_CURRENT_PROPOSED_INDEXES = (
    ("ix_node_field_pending_review_nodes", "node_field_values"),
    ("ix_node_attribute_pending_review_nodes", "node_attribute_values"),
    ("ix_node_taxon_pending_review_nodes", "node_taxon_values"),
    ("ix_node_book_binding_pending_review_nodes", "node_book_bindings"),
    ("ix_node_decomposition_pending_review_nodes", "node_decomposition_proposals"),
)
_TAG_INDEX = ("ix_node_tag_pending_review_nodes", "node_tags")


def upgrade() -> None:
    for index_name, table_name in _CURRENT_PROPOSED_INDEXES:
        op.create_index(
            index_name,
            table_name,
            ["workspace_id", "node_id"],
            unique=False,
            postgresql_where=sa.text("is_current AND review_state = 'proposed'"),
        )
    op.create_index(
        _TAG_INDEX[0],
        _TAG_INDEX[1],
        ["workspace_id", "node_id"],
        unique=False,
        postgresql_where=sa.text("review_state = 'proposed'"),
    )


def downgrade() -> None:
    op.drop_index(_TAG_INDEX[0], table_name=_TAG_INDEX[1])
    for index_name, table_name in reversed(_CURRENT_PROPOSED_INDEXES):
        op.drop_index(index_name, table_name=table_name)
