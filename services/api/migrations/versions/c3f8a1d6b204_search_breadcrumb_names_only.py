"""Search the breadcrumb by its part names, never by its JSON.

The projection stores each breadcrumb part as an object (id, name, kind_key and,
since record codes, code). Feeding ``breadcrumb::text`` to ``to_tsvector`` put the
JSON keys, ids, UUID fragments, codes and even ``null`` into every record's search
text, so every record inside box 12 matched "12" and a search for "name" or "null"
matched almost everything. This revision builds the breadcrumb weight from the part
names only and rebuilds the affected vectors.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "c3f8a1d6b204"
down_revision: str | Sequence[str] | None = "b7c4e1a9d325"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION pandary_breadcrumb_text(breadcrumb jsonb)
        RETURNS text
        LANGUAGE sql IMMUTABLE AS $$
            SELECT coalesce(
                string_agg(part ->> 'name', ' '),
                ''
            )
            FROM jsonb_array_elements(
                CASE
                    WHEN jsonb_typeof(breadcrumb) = 'array' THEN breadcrumb
                    ELSE '[]'::jsonb
                END
            ) AS part
            WHERE jsonb_typeof(part) = 'object'
        $$
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION pandary_catalogue_search_vector() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            BEGIN
                NEW.search_vector :=
                    setweight(to_tsvector('simple', coalesce(NEW.title, '')), 'A') ||
                    setweight(to_tsvector('simple', coalesce(NEW.description, '')), 'B') ||
                    setweight(to_tsvector('simple', coalesce(NEW.evidence_text, '')), 'B') ||
                    setweight(to_tsvector('simple', coalesce(NEW.taxonomy_paths::text, '')), 'B') ||
                    setweight(to_tsvector('simple', coalesce(NEW.attributes::text, '')), 'C') ||
                    setweight(to_tsvector('simple', coalesce(NEW.bibliographic::text, '')), 'C') ||
                    setweight(to_tsvector('simple', pandary_breadcrumb_text(NEW.breadcrumb)), 'D');
                NEW.search_vector_truncated := false;
            EXCEPTION WHEN SQLSTATE '54000' THEN
                NEW.search_vector_truncated := true;
                NEW.search_vector := to_tsvector(
                    'simple',
                    left(concat_ws(' ', NEW.title, NEW.description, NEW.evidence_text,
                                   NEW.taxonomy_paths::text, NEW.attributes::text,
                                   NEW.bibliographic::text,
                                   pandary_breadcrumb_text(NEW.breadcrumb)), 16384)
                );
            END;
            RETURN NEW;
        END;
        $$
        """
    )
    # Touch the watched column so every stored vector is rebuilt without JSON.
    op.execute("UPDATE catalogue_documents SET breadcrumb = breadcrumb")


def downgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION pandary_catalogue_search_vector() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            BEGIN
                NEW.search_vector :=
                    setweight(to_tsvector('simple', coalesce(NEW.title, '')), 'A') ||
                    setweight(to_tsvector('simple', coalesce(NEW.description, '')), 'B') ||
                    setweight(to_tsvector('simple', coalesce(NEW.evidence_text, '')), 'B') ||
                    setweight(to_tsvector('simple', coalesce(NEW.taxonomy_paths::text, '')), 'B') ||
                    setweight(to_tsvector('simple', coalesce(NEW.attributes::text, '')), 'C') ||
                    setweight(to_tsvector('simple', coalesce(NEW.bibliographic::text, '')), 'C') ||
                    setweight(to_tsvector('simple', coalesce(NEW.breadcrumb::text, '')), 'D');
                NEW.search_vector_truncated := false;
            EXCEPTION WHEN SQLSTATE '54000' THEN
                NEW.search_vector_truncated := true;
                NEW.search_vector := to_tsvector(
                    'simple',
                    left(concat_ws(' ', NEW.title, NEW.description, NEW.evidence_text,
                                   NEW.taxonomy_paths::text, NEW.attributes::text,
                                   NEW.bibliographic::text, NEW.breadcrumb::text), 16384)
                );
            END;
            RETURN NEW;
        END;
        $$
        """
    )
    op.execute("UPDATE catalogue_documents SET title = title")
    op.execute("DROP FUNCTION IF EXISTS pandary_breadcrumb_text(jsonb)")
