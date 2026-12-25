"""Keep full document evidence searchable when PostgreSQL's tsvector size limit is reached.

Revision ID: c7f901e4d326
Revises: b6e8f0d3c215
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c7f901e4d326"
down_revision: str | Sequence[str] | None = "b6e8f0d3c215"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "catalogue_documents",
        sa.Column(
            "search_vector_truncated",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.execute(
        r"""
CREATE OR REPLACE FUNCTION pandary_large_text_matches(source_text text, target_query tsquery)
RETURNS boolean LANGUAGE sql STABLE STRICT AS $function$
    WITH query_words AS (
        SELECT array_agg(DISTINCT word) AS words
        FROM regexp_matches(target_query::text, $regex$'(?:\\.|''|[^'\\])*'$regex$, 'g') AS matched
        CROSS JOIN LATERAL unnest(tsvector_to_array(matched[1]::tsvector)) AS word
    ),
    tokens AS (
        SELECT parsed.lexemes,
               sum(CASE WHEN parsed.lexemes IS NULL THEN 0 ELSE 1 END)
                   OVER (ORDER BY parsed.ordinality) AS position
        FROM ts_debug('simple', source_text) WITH ORDINALITY AS parsed
    ),
    relevant AS (
        SELECT lexeme, least(tokens.position, 16383) AS position
        FROM tokens
        CROSS JOIN LATERAL unnest(tokens.lexemes) AS lexeme
        CROSS JOIN query_words
        WHERE lexeme = ANY(query_words.words)
    ),
    positions AS (
        SELECT lexeme, array_agg(DISTINCT position ORDER BY position) AS values
        FROM relevant GROUP BY lexeme
    )
    SELECT coalesce(string_agg(
        array_to_tsvector(ARRAY[lexeme])::text || ':' || array_to_string(values[1:256], ','),
        ' '
    ), '')::tsvector @@ target_query
    FROM positions
$function$;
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


def downgrade() -> None:
    op.execute("LOCK TABLE document_revisions IN ACCESS EXCLUSIVE MODE")
    op.execute("LOCK TABLE catalogue_documents IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(
        sa.text("SELECT EXISTS (SELECT 1 FROM catalogue_documents WHERE search_vector_truncated)")
    ):
        raise RuntimeError(
            "Large lexical projections have retained data; downgrade requires a backup restore"
        )
    op.execute(
        """
        DO $$
        DECLARE retained_body text;
        BEGIN
            FOR retained_body IN SELECT plain_text FROM document_revisions LOOP
                BEGIN
                    PERFORM to_tsvector('simple', retained_body);
                EXCEPTION WHEN SQLSTATE '54000' THEN
                    RAISE EXCEPTION USING MESSAGE =
                        'Retained large document history requires a backup restore before downgrade';
                END;
            END LOOP;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION pandary_catalogue_search_vector() RETURNS trigger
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
    op.execute("DROP FUNCTION pandary_large_text_matches(text, tsquery)")
    op.drop_column("catalogue_documents", "search_vector_truncated")
