"""add governed category lifecycle fields

Revision ID: c8a4e2d1b609
Revises: b7d9e4c1f6a2
Create Date: 2026-08-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c8a4e2d1b609"
down_revision: str | Sequence[str] | None = "b7d9e4c1f6a2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("taxons", sa.Column("normalized_name", sa.String(length=240), nullable=True))
    op.add_column("taxons", sa.Column("revision", sa.Integer(), nullable=False, server_default="1"))
    op.add_column(
        "taxons", sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0")
    )
    op.add_column(
        "taxons", sa.Column("origin", sa.String(length=16), nullable=False, server_default="legacy")
    )
    op.add_column(
        "taxons",
        sa.Column(
            "governance_state", sa.String(length=16), nullable=False, server_default="legacy"
        ),
    )
    op.add_column("taxons", sa.Column("archive_operation_id", sa.UUID(), nullable=True))
    # Existing taxonomy was free-form (not necessarily model-created); preserving
    # it as legacy makes history readable without granting it new governed identity.
    op.execute("UPDATE taxons SET normalized_name = lower(trim(display_name))")
    op.alter_column("taxons", "normalized_name", nullable=False)
    op.create_check_constraint("taxon_positive_revision", "taxons", "revision > 0")
    op.create_check_constraint("taxon_nonnegative_sort_order", "taxons", "sort_order >= 0")
    op.create_check_constraint(
        "taxon_category_origin", "taxons", "origin IN ('seed', 'user', 'legacy')"
    )
    op.create_check_constraint(
        "taxon_category_governance", "taxons", "governance_state IN ('governed', 'legacy')"
    )
    op.create_index(
        "uq_taxon_root_normalized_name",
        "taxons",
        ["workspace_id", "normalized_name"],
        unique=True,
        postgresql_where=sa.text("parent_id IS NULL AND governance_state = 'governed'"),
    )
    op.create_index(
        "ix_node_taxon_current_reverse",
        "node_taxon_values",
        ["workspace_id", "taxon_id", "node_id"],
        postgresql_where=sa.text("is_current"),
    )
    op.execute(
        "DROP TRIGGER IF EXISTS trg_catalogue_documents_search_vector ON catalogue_documents"
    )
    op.execute("DROP FUNCTION IF EXISTS pandary_catalogue_search_vector()")
    op.execute(
        """
        CREATE FUNCTION pandary_catalogue_search_vector() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            NEW.search_vector :=
                setweight(to_tsvector('simple', coalesce(NEW.title, '')), 'A') ||
                setweight(to_tsvector('simple', coalesce(NEW.description, '')), 'B') ||
                setweight(to_tsvector('simple', coalesce(NEW.evidence_text, '')), 'B') ||
                setweight(to_tsvector('simple', coalesce(NEW.taxonomy_paths::text, '')), 'B') ||
                setweight(to_tsvector('simple', coalesce(NEW.attributes::text, '')), 'C') ||
                setweight(to_tsvector('simple', coalesce(NEW.bibliographic::text, '')), 'C') ||
                setweight(to_tsvector('simple', coalesce(NEW.breadcrumb::text, '')), 'D');
            RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_catalogue_documents_search_vector
        BEFORE INSERT OR UPDATE OF title, description, evidence_text, taxonomy_paths,
            attributes, bibliographic, breadcrumb ON catalogue_documents
        FOR EACH ROW EXECUTE FUNCTION pandary_catalogue_search_vector()
        """
    )
    op.execute("UPDATE catalogue_documents SET taxonomy_paths = taxonomy_paths")
    op.create_index(
        "uq_taxon_child_normalized_name",
        "taxons",
        ["workspace_id", "parent_id", "normalized_name"],
        unique=True,
        postgresql_where=sa.text("parent_id IS NOT NULL AND governance_state = 'governed'"),
    )


def downgrade() -> None:
    op.execute(
        "DROP TRIGGER IF EXISTS trg_catalogue_documents_search_vector ON catalogue_documents"
    )
    op.execute("DROP FUNCTION IF EXISTS pandary_catalogue_search_vector()")
    op.execute(
        """
        CREATE FUNCTION pandary_catalogue_search_vector() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            NEW.search_vector :=
                setweight(to_tsvector('simple', coalesce(NEW.title, '')), 'A') ||
                setweight(to_tsvector('simple', coalesce(NEW.description, '')), 'B') ||
                setweight(to_tsvector('simple', coalesce(NEW.evidence_text, '')), 'B') ||
                setweight(to_tsvector('simple', coalesce(NEW.attributes::text, '')), 'C') ||
                setweight(to_tsvector('simple', coalesce(NEW.bibliographic::text, '')), 'C') ||
                setweight(to_tsvector('simple', coalesce(NEW.breadcrumb::text, '')), 'D');
            RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_catalogue_documents_search_vector
        BEFORE INSERT OR UPDATE OF title, description, evidence_text, attributes,
            bibliographic, breadcrumb ON catalogue_documents
        FOR EACH ROW EXECUTE FUNCTION pandary_catalogue_search_vector()
        """
    )
    # The restored trigger no longer watches taxonomy_paths. Touch a watched
    # column so every vector is actually rebuilt without Category terms.
    op.execute("UPDATE catalogue_documents SET title = title")
    op.drop_index("ix_node_taxon_current_reverse", table_name="node_taxon_values")
    op.drop_index("uq_taxon_child_normalized_name", table_name="taxons")
    op.drop_index("uq_taxon_root_normalized_name", table_name="taxons")
    op.drop_constraint("taxon_category_governance", "taxons", type_="check")
    op.drop_constraint("taxon_category_origin", "taxons", type_="check")
    op.drop_constraint("taxon_nonnegative_sort_order", "taxons", type_="check")
    op.drop_constraint("taxon_positive_revision", "taxons", type_="check")
    op.drop_column("taxons", "governance_state")
    op.drop_column("taxons", "archive_operation_id")
    op.drop_column("taxons", "origin")
    op.drop_column("taxons", "sort_order")
    op.drop_column("taxons", "revision")
    op.drop_column("taxons", "normalized_name")
