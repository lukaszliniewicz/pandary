"""add saved views and enforce unique contributor names

Revision ID: a7c3e1f9b204
Revises: e4b8c2a9d713
Create Date: 2026-12-23

The downgrade restores the old contributor index and drops the saved views table.
It cannot split contributor rows that the upgrade merged, because the duplicates
are deleted and their edition links are repointed to the oldest row.
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a7c3e1f9b204"
down_revision: str | Sequence[str] | None = "e4b8c2a9d713"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _merge_duplicate_contributors(connection: sa.Connection) -> None:
    rows = (
        connection.execute(
            sa.text(
                """
            SELECT id, workspace_id, display_name, sort_name, external_identifiers, created_at,
                   lower(display_name) AS normalized
            FROM book_contributors
            ORDER BY workspace_id, lower(display_name), created_at, id
            """
            )
        )
        .mappings()
        .all()
    )
    groups: list[list[sa.RowMapping]] = []
    current: list[sa.RowMapping] = []
    current_key: tuple[object, object] | None = None
    for row in rows:
        key = (row["workspace_id"], row["normalized"])
        if key != current_key:
            if current:
                groups.append(current)
            current = [row]
            current_key = key
        else:
            current.append(row)
    if current:
        groups.append(current)

    for group in groups:
        if len(group) < 2:
            continue
        keeper = group[0]
        duplicates = group[1:]
        keeper_sort_name = keeper["sort_name"]
        if not (isinstance(keeper_sort_name, str) and keeper_sort_name.strip()):
            for duplicate in duplicates:
                sort_name = duplicate["sort_name"]
                if isinstance(sort_name, str) and sort_name.strip():
                    keeper_sort_name = sort_name
                    break
        keeper_external = keeper["external_identifiers"] or {}
        if not keeper_external:
            for duplicate in duplicates:
                external = duplicate["external_identifiers"] or {}
                if external:
                    keeper_external = external
                    break
        if keeper_sort_name != keeper["sort_name"] or keeper_external != (
            keeper["external_identifiers"] or {}
        ):
            connection.execute(
                sa.text(
                    """
                    UPDATE book_contributors
                    SET sort_name = :sort_name,
                        external_identifiers = CAST(:external_identifiers AS jsonb)
                    WHERE id = :id
                    """
                ),
                {
                    "id": keeper["id"],
                    "sort_name": keeper_sort_name,
                    "external_identifiers": json.dumps(keeper_external),
                },
            )
        for duplicate in duplicates:
            # An edition may already credit the kept contributor at the same role and
            # position.  Repointing that duplicate row would break the primary key, so
            # the redundant attribution is dropped once its credited name is kept.
            connection.execute(
                sa.text(
                    """
                    UPDATE book_edition_contributors AS kept_row
                    SET credited_as = duplicate_row.credited_as
                    FROM book_edition_contributors AS duplicate_row
                    WHERE kept_row.contributor_id = :keeper_id
                      AND kept_row.credited_as IS NULL
                      AND duplicate_row.contributor_id = :duplicate_id
                      AND duplicate_row.credited_as IS NOT NULL
                      AND duplicate_row.workspace_id = kept_row.workspace_id
                      AND duplicate_row.edition_id = kept_row.edition_id
                      AND duplicate_row.role = kept_row.role
                      AND duplicate_row.position = kept_row.position
                    """
                ),
                {"duplicate_id": duplicate["id"], "keeper_id": keeper["id"]},
            )
            connection.execute(
                sa.text(
                    """
                    DELETE FROM book_edition_contributors AS duplicate_row
                    WHERE duplicate_row.contributor_id = :duplicate_id
                      AND EXISTS (
                          SELECT 1
                          FROM book_edition_contributors AS kept_row
                          WHERE kept_row.workspace_id = duplicate_row.workspace_id
                            AND kept_row.contributor_id = :keeper_id
                            AND kept_row.edition_id = duplicate_row.edition_id
                            AND kept_row.role = duplicate_row.role
                            AND kept_row.position = duplicate_row.position
                      )
                    """
                ),
                {"duplicate_id": duplicate["id"], "keeper_id": keeper["id"]},
            )
            connection.execute(
                sa.text(
                    """
                    UPDATE book_edition_contributors
                    SET contributor_id = :keeper_id
                    WHERE contributor_id = :duplicate_id
                    """
                ),
                {"duplicate_id": duplicate["id"], "keeper_id": keeper["id"]},
            )
            connection.execute(
                sa.text("DELETE FROM book_contributors WHERE id = :duplicate_id"),
                {"duplicate_id": duplicate["id"]},
            )


def upgrade() -> None:
    op.create_table(
        "saved_views",
        sa.Column("id", sa.UUID(), nullable=False),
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
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("normalized_name", sa.String(length=240), nullable=False),
        sa.Column(
            "query",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.CheckConstraint(
            "revision > 0",
            name="ck_saved_views_saved_view_positive_revision",
        ),
        sa.CheckConstraint(
            "length(btrim(name)) > 0",
            name="ck_saved_views_saved_view_nonblank_name",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_saved_views_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_saved_views"),
        sa.UniqueConstraint(
            "workspace_id",
            "id",
            name="uq_saved_views_workspace_id_id",
        ),
        sa.UniqueConstraint(
            "workspace_id",
            "normalized_name",
            name="uq_saved_views_workspace_id_normalized_name",
        ),
    )
    op.create_index(
        "ix_saved_views_workspace_id",
        "saved_views",
        ["workspace_id"],
        unique=False,
    )
    _merge_duplicate_contributors(op.get_bind())
    op.drop_index("ix_book_contributors_workspace_name", table_name="book_contributors")
    op.create_index(
        "uq_book_contributors_workspace_lower_display_name",
        "book_contributors",
        ["workspace_id", sa.text("lower(display_name)")],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index(
        "uq_book_contributors_workspace_lower_display_name",
        table_name="book_contributors",
    )
    op.create_index(
        "ix_book_contributors_workspace_name",
        "book_contributors",
        ["workspace_id", "display_name"],
        unique=False,
    )
    op.drop_index("ix_saved_views_workspace_id", table_name="saved_views")
    op.drop_table("saved_views")
