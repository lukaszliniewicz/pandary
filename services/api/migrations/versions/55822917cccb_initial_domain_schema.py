"""initial domain schema

Revision ID: 55822917cccb
Revises:
Create Date: 2026-08-03 05:18:09.498582
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "55822917cccb"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _install_extensions() -> None:
    # The native deployment path cannot rely on the Compose image's init scripts.
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute("CREATE EXTENSION IF NOT EXISTS unaccent")


def _install_integrity_triggers() -> None:
    op.execute(
        """
        CREATE FUNCTION pandary_guard_node_parent() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            -- Serialize containment mutations within a workspace so concurrent moves
            -- cannot each observe a tree that is safe only before the other commits.
            PERFORM pg_advisory_xact_lock(hashtextextended(NEW.workspace_id::text, 0));

            IF NEW.parent_id IS NULL THEN
                RETURN NEW;
            END IF;
            IF NEW.parent_id = NEW.id THEN
                RAISE EXCEPTION 'a node cannot contain itself' USING ERRCODE = '23514';
            END IF;
            IF EXISTS (
                WITH RECURSIVE ancestors AS (
                    SELECT id, parent_id
                    FROM nodes
                    WHERE workspace_id = NEW.workspace_id AND id = NEW.parent_id
                    UNION ALL
                    SELECT parent.id, parent.parent_id
                    FROM nodes AS parent
                    JOIN ancestors AS child ON parent.id = child.parent_id
                    WHERE parent.workspace_id = NEW.workspace_id
                )
                SELECT 1 FROM ancestors WHERE id = NEW.id
            ) THEN
                RAISE EXCEPTION 'containment cycle detected' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_nodes_guard_parent
        BEFORE INSERT OR UPDATE OF parent_id, workspace_id ON nodes
        FOR EACH ROW EXECUTE FUNCTION pandary_guard_node_parent()
        """
    )
    op.execute(
        """
        CREATE FUNCTION pandary_reject_mutation() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION '% is append-only', TG_TABLE_NAME USING ERRCODE = '55000';
        END;
        $$
        """
    )
    for table_name in ("containment_events", "audit_events", "change_events"):
        op.execute(
            f"""
            CREATE TRIGGER trg_{table_name}_append_only
            BEFORE UPDATE OR DELETE ON {table_name}
            FOR EACH ROW EXECUTE FUNCTION pandary_reject_mutation()
            """
        )
    op.execute(
        """
        CREATE FUNCTION pandary_guard_available_media() RETURNS trigger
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
    op.execute(
        """
        CREATE TRIGGER trg_media_assets_immutable_content
        BEFORE UPDATE ON media_assets
        FOR EACH ROW EXECUTE FUNCTION pandary_guard_available_media()
        """
    )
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


def _drop_integrity_functions() -> None:
    op.execute(
        "DROP TRIGGER IF EXISTS trg_catalogue_documents_search_vector ON catalogue_documents"
    )
    op.execute("DROP TRIGGER IF EXISTS trg_media_assets_immutable_content ON media_assets")
    for table_name in ("containment_events", "audit_events", "change_events"):
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table_name}_append_only ON {table_name}")
    op.execute("DROP TRIGGER IF EXISTS trg_nodes_guard_parent ON nodes")
    op.execute("DROP FUNCTION IF EXISTS pandary_catalogue_search_vector()")
    op.execute("DROP FUNCTION IF EXISTS pandary_guard_available_media()")
    op.execute("DROP FUNCTION IF EXISTS pandary_reject_mutation()")
    op.execute("DROP FUNCTION IF EXISTS pandary_guard_node_parent()")


def upgrade() -> None:
    _install_extensions()
    # ### commands auto generated by Alembic - please adjust! ###
    op.create_table(
        "accounts",
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("normalized_email", sa.String(length=320), nullable=False),
        sa.Column("display_name", sa.String(length=160), nullable=True),
        sa.Column("password_hash", sa.String(length=512), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("is_system_admin", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounts")),
        sa.UniqueConstraint("normalized_email", name=op.f("uq_accounts_normalized_email")),
    )
    op.create_table(
        "tool_definition_revisions",
        sa.Column("stable_name", sa.String(length=160), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column(
            "input_schema",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "output_schema",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("privacy_class", sa.String(length=80), nullable=False),
        sa.Column(
            "adapter_requirements",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "revision > 0",
            name=op.f("ck_tool_definition_revisions_tool_definition_positive_revision"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tool_definition_revisions")),
        sa.UniqueConstraint(
            "stable_name",
            "revision",
            name=op.f("uq_tool_definition_revisions_stable_name_revision"),
        ),
    )
    op.create_table(
        "workspaces",
        sa.Column("owner_account_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("slug", sa.String(length=80), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["owner_account_id"],
            ["accounts.id"],
            name=op.f("fk_workspaces_owner_account_id_accounts"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workspaces")),
        sa.UniqueConstraint("slug", name=op.f("uq_workspaces_slug")),
    )
    op.create_table(
        "attribute_definitions",
        sa.Column("stable_key", sa.String(length=160), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("display_name", sa.String(length=240), nullable=False),
        sa.Column("value_type", sa.String(length=24), nullable=False),
        sa.Column(
            "value_schema",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("facetable", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("searchable", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("display_priority", sa.Integer(), nullable=False),
        sa.Column(
            "search_weight", sa.Numeric(precision=6, scale=3), server_default="1.0", nullable=False
        ),
        sa.Column(
            "active_from",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "value_type IN ('text', 'number', 'boolean', 'enum', 'taxon', 'date', 'interval', 'measurement', 'identifier', 'json')",
            name=op.f("ck_attribute_definitions_attribute_value_type"),
        ),
        sa.CheckConstraint(
            "revision > 0", name=op.f("ck_attribute_definitions_attribute_positive_revision")
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_attribute_definitions_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_attribute_definitions")),
        sa.UniqueConstraint(
            "workspace_id",
            "stable_key",
            "revision",
            name=op.f("uq_attribute_definitions_workspace_id_stable_key_revision"),
        ),
    )
    op.create_index(
        op.f("ix_attribute_definitions_workspace_id"),
        "attribute_definitions",
        ["workspace_id"],
        unique=False,
    )
    op.create_table(
        "book_contributors",
        sa.Column("display_name", sa.String(length=500), nullable=False),
        sa.Column("sort_name", sa.String(length=500), nullable=True),
        sa.Column(
            "external_identifiers",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_book_contributors_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_book_contributors")),
    )
    op.create_index(
        op.f("ix_book_contributors_workspace_id"),
        "book_contributors",
        ["workspace_id"],
        unique=False,
    )
    op.create_index(
        "ix_book_contributors_workspace_name",
        "book_contributors",
        ["workspace_id", "display_name"],
        unique=False,
    )
    op.create_table(
        "book_works",
        sa.Column("canonical_title", sa.String(length=1000), nullable=True),
        sa.Column("sort_title", sa.String(length=1000), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("original_language", sa.String(length=32), nullable=True),
        sa.Column("first_publication_date", sa.Date(), nullable=True),
        sa.Column(
            "external_identifiers",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "subjects", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False
        ),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_book_works_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_book_works")),
    )
    op.create_index(
        op.f("ix_book_works_workspace_id"), "book_works", ["workspace_id"], unique=False
    )
    op.create_index(
        "ix_book_works_workspace_title",
        "book_works",
        ["workspace_id", "canonical_title"],
        unique=False,
    )
    op.create_table(
        "change_events",
        sa.Column("sequence", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("entity_type", sa.String(length=80), nullable=False),
        sa.Column("entity_id", sa.UUID(), nullable=False),
        sa.Column("operation", sa.String(length=32), nullable=False),
        sa.Column("entity_version", sa.Integer(), nullable=True),
        sa.Column(
            "changed_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("operation_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_change_events_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("sequence", name=op.f("pk_change_events")),
        sa.UniqueConstraint("id", name=op.f("uq_change_events_id")),
    )
    op.create_index(
        "ix_change_events_workspace_sequence",
        "change_events",
        ["workspace_id", "sequence"],
        unique=False,
    )
    op.create_table(
        "devices",
        sa.Column("account_id", sa.UUID(), nullable=False),
        sa.Column("display_name", sa.String(length=160), nullable=False),
        sa.Column("platform", sa.String(length=32), nullable=False),
        sa.Column("app_version", sa.String(length=64), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_devices_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_devices_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_devices")),
    )
    op.create_index(op.f("ix_devices_workspace_id"), "devices", ["workspace_id"], unique=False)
    op.create_table(
        "idempotency_records",
        sa.Column("scope_key", sa.String(length=200), nullable=False),
        sa.Column("idempotency_key", sa.String(length=200), nullable=False),
        sa.Column("http_method", sa.String(length=12), nullable=False),
        sa.Column("request_path", sa.String(length=1000), nullable=False),
        sa.Column("request_hash", sa.LargeBinary(), nullable=False),
        sa.Column("state", sa.String(length=20), server_default="processing", nullable=False),
        sa.Column("response_status", sa.Integer(), nullable=True),
        sa.Column("response_body", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("resource_type", sa.String(length=80), nullable=True),
        sa.Column("resource_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "state IN ('processing', 'completed', 'failed')",
            name=op.f("ck_idempotency_records_idempotency_state"),
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_idempotency_records_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_idempotency_records")),
        sa.UniqueConstraint(
            "workspace_id",
            "scope_key",
            "idempotency_key",
            name=op.f("uq_idempotency_records_workspace_id_scope_key_idempotency_key"),
        ),
    )
    op.create_index(
        "ix_idempotency_records_expiry", "idempotency_records", ["expires_at"], unique=False
    )
    op.create_index(
        op.f("ix_idempotency_records_workspace_id"),
        "idempotency_records",
        ["workspace_id"],
        unique=False,
    )
    op.create_table(
        "media_assets",
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("storage_key", sa.String(length=1024), nullable=False),
        sa.Column("mime_type", sa.String(length=255), nullable=False),
        sa.Column("byte_size", sa.BigInteger(), nullable=False),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("duration_ms", sa.BigInteger(), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="pending", nullable=False),
        sa.Column("original_asset_id", sa.UUID(), nullable=True),
        sa.Column(
            "derivation",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'available', 'quarantined', 'failed', 'deleted')",
            name=op.f("ck_media_assets_media_status"),
        ),
        sa.CheckConstraint("byte_size >= 0", name=op.f("ck_media_assets_media_nonnegative_size")),
        sa.CheckConstraint(
            "octet_length(sha256) = 64", name=op.f("ck_media_assets_media_sha256_hex_length")
        ),
        sa.ForeignKeyConstraint(
            ["original_asset_id"],
            ["media_assets.id"],
            name=op.f("fk_media_assets_original_asset_id_media_assets"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_media_assets_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_media_assets")),
        sa.UniqueConstraint("storage_key", name=op.f("uq_media_assets_storage_key")),
        sa.UniqueConstraint("workspace_id", "id", name=op.f("uq_media_assets_workspace_id_id")),
        sa.UniqueConstraint(
            "workspace_id", "sha256", name=op.f("uq_media_assets_workspace_id_sha256")
        ),
    )
    op.create_index(
        op.f("ix_media_assets_workspace_id"), "media_assets", ["workspace_id"], unique=False
    )
    op.create_table(
        "model_roles",
        sa.Column("stable_key", sa.String(length=160), nullable=False),
        sa.Column("display_name", sa.String(length=240), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_model_roles_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_roles")),
        sa.UniqueConstraint(
            "workspace_id", "stable_key", name=op.f("uq_model_roles_workspace_id_stable_key")
        ),
    )
    op.create_index(
        op.f("ix_model_roles_workspace_id"), "model_roles", ["workspace_id"], unique=False
    )
    op.create_table(
        "node_kinds",
        sa.Column("stable_key", sa.String(length=80), nullable=False),
        sa.Column("display_name", sa.String(length=120), nullable=False),
        sa.Column("icon", sa.String(length=80), nullable=True),
        sa.Column("suggests_children", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("label_by_default", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("usually_portable", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("is_structural", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("sort_order", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "settings", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_node_kinds_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_node_kinds")),
        sa.UniqueConstraint("workspace_id", "id", name=op.f("uq_node_kinds_workspace_id_id")),
        sa.UniqueConstraint(
            "workspace_id", "stable_key", name=op.f("uq_node_kinds_workspace_id_stable_key")
        ),
    )
    op.create_index(
        op.f("ix_node_kinds_workspace_id"), "node_kinds", ["workspace_id"], unique=False
    )
    op.create_table(
        "outbox_events",
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("event_key", sa.String(length=240), nullable=False),
        sa.Column("topic", sa.String(length=160), nullable=False),
        sa.Column("aggregate_type", sa.String(length=80), nullable=False),
        sa.Column("aggregate_id", sa.UUID(), nullable=False),
        sa.Column(
            "payload", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column("state", sa.String(length=20), server_default="pending", nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "available_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "state IN ('pending', 'publishing', 'published', 'completed', 'retry_wait', 'dead_letter')",
            name=op.f("ck_outbox_events_outbox_state"),
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_outbox_events_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_outbox_events")),
        sa.UniqueConstraint("event_key", name=op.f("uq_outbox_events_event_key")),
    )
    op.create_index(
        "ix_outbox_events_dispatch",
        "outbox_events",
        ["state", "available_at", "priority"],
        unique=False,
    )
    op.create_table(
        "processing_profiles",
        sa.Column("stable_key", sa.String(length=160), nullable=False),
        sa.Column("display_name", sa.String(length=240), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_processing_profiles_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_processing_profiles")),
        sa.UniqueConstraint(
            "workspace_id",
            "stable_key",
            name=op.f("uq_processing_profiles_workspace_id_stable_key"),
        ),
    )
    op.create_index(
        op.f("ix_processing_profiles_workspace_id"),
        "processing_profiles",
        ["workspace_id"],
        unique=False,
    )
    op.create_table(
        "provider_connections",
        sa.Column("provider_type", sa.String(length=80), nullable=False),
        sa.Column("display_name", sa.String(length=160), nullable=False),
        sa.Column("base_url", sa.Text(), nullable=True),
        sa.Column("project", sa.String(length=320), nullable=True),
        sa.Column("location", sa.String(length=160), nullable=True),
        sa.Column("auth_strategy", sa.String(length=80), nullable=False),
        sa.Column("credential_ciphertext", sa.LargeBinary(), nullable=True),
        sa.Column("credential_key_version", sa.Integer(), nullable=True),
        sa.Column(
            "transport_settings",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("privacy_notes", sa.Text(), nullable=True),
        sa.Column("timeout_seconds", sa.Integer(), nullable=False),
        sa.Column("concurrency_limit", sa.Integer(), nullable=False),
        sa.Column("lifecycle_state", sa.String(length=16), server_default="draft", nullable=False),
        sa.Column("health_state", sa.String(length=24), server_default="unknown", nullable=False),
        sa.Column("last_tested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "lifecycle_state IN ('draft', 'tested', 'active', 'retired')",
            name=op.f("ck_provider_connections_provider_connection_lifecycle"),
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_provider_connections_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_provider_connections")),
        sa.UniqueConstraint(
            "workspace_id",
            "display_name",
            name=op.f("uq_provider_connections_workspace_id_display_name"),
        ),
    )
    op.create_index(
        op.f("ix_provider_connections_workspace_id"),
        "provider_connections",
        ["workspace_id"],
        unique=False,
    )
    op.create_table(
        "review_decisions",
        sa.Column("subject_type", sa.String(length=80), nullable=False),
        sa.Column("subject_id", sa.UUID(), nullable=False),
        sa.Column("decision", sa.String(length=20), nullable=False),
        sa.Column("reviewer_account_id", sa.UUID(), nullable=False),
        sa.Column("before_value", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("after_value", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column(
            "decided_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "decision IN ('accept', 'edit', 'reject', 'supersede', 'good_enough')",
            name=op.f("ck_review_decisions_review_decision"),
        ),
        sa.ForeignKeyConstraint(
            ["reviewer_account_id"],
            ["accounts.id"],
            name=op.f("fk_review_decisions_reviewer_account_id_accounts"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_review_decisions_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_review_decisions")),
    )
    op.create_index(
        "ix_review_decisions_subject",
        "review_decisions",
        ["subject_type", "subject_id", "decided_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_review_decisions_workspace_id"), "review_decisions", ["workspace_id"], unique=False
    )
    op.create_table(
        "tags",
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("normalized_name", sa.String(length=160), nullable=False),
        sa.Column("colour", sa.String(length=32), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_tags_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tags")),
        sa.UniqueConstraint(
            "workspace_id", "normalized_name", name=op.f("uq_tags_workspace_id_normalized_name")
        ),
    )
    op.create_index(op.f("ix_tags_workspace_id"), "tags", ["workspace_id"], unique=False)
    op.create_table(
        "task_contract_revisions",
        sa.Column("stable_key", sa.String(length=160), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("display_name", sa.String(length=240), nullable=False),
        sa.Column(
            "input_schema",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "output_schema",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "capability_requirements",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "validation_policy",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "resource_policy",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("privacy_class", sa.String(length=80), nullable=False),
        sa.Column("partial_output_useful", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "revision > 0", name=op.f("ck_task_contract_revisions_task_contract_positive_revision")
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_task_contract_revisions_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_task_contract_revisions")),
        sa.UniqueConstraint(
            "workspace_id",
            "stable_key",
            "revision",
            name=op.f("uq_task_contract_revisions_workspace_id_stable_key_revision"),
        ),
    )
    op.create_index(
        op.f("ix_task_contract_revisions_workspace_id"),
        "task_contract_revisions",
        ["workspace_id"],
        unique=False,
    )
    op.create_table(
        "taxons",
        sa.Column("parent_id", sa.UUID(), nullable=True),
        sa.Column("stable_key", sa.String(length=160), nullable=False),
        sa.Column("display_name", sa.String(length=240), nullable=False),
        sa.Column(
            "localized_labels",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "synonyms", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False
        ),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "parent_id IS NULL OR parent_id <> id", name=op.f("ck_taxons_taxon_not_own_parent")
        ),
        sa.ForeignKeyConstraint(
            ["parent_id"],
            ["taxons.id"],
            name=op.f("fk_taxons_parent_id_taxons"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_taxons_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_taxons")),
        sa.UniqueConstraint(
            "workspace_id", "stable_key", name=op.f("uq_taxons_workspace_id_stable_key")
        ),
    )
    op.create_index(op.f("ix_taxons_parent_id"), "taxons", ["parent_id"], unique=False)
    op.create_index(op.f("ix_taxons_workspace_id"), "taxons", ["workspace_id"], unique=False)
    op.create_table(
        "tool_connections",
        sa.Column("adapter_type", sa.String(length=120), nullable=False),
        sa.Column("display_name", sa.String(length=160), nullable=False),
        sa.Column("endpoint", sa.Text(), nullable=True),
        sa.Column("credential_ciphertext", sa.LargeBinary(), nullable=True),
        sa.Column("credential_key_version", sa.Integer(), nullable=True),
        sa.Column(
            "options", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column(
            "rate_limits",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "cache_policy",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("attribution_requirements", sa.Text(), nullable=True),
        sa.Column("privacy_notes", sa.Text(), nullable=True),
        sa.Column("lifecycle_state", sa.String(length=16), server_default="draft", nullable=False),
        sa.Column("health_state", sa.String(length=24), server_default="unknown", nullable=False),
        sa.Column("last_tested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "lifecycle_state IN ('draft', 'tested', 'active', 'retired')",
            name=op.f("ck_tool_connections_tool_connection_lifecycle"),
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_tool_connections_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tool_connections")),
        sa.UniqueConstraint(
            "workspace_id",
            "display_name",
            name=op.f("uq_tool_connections_workspace_id_display_name"),
        ),
    )
    op.create_index(
        op.f("ix_tool_connections_workspace_id"), "tool_connections", ["workspace_id"], unique=False
    )
    op.create_table(
        "tool_policy_revisions",
        sa.Column("stable_key", sa.String(length=160), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("display_name", sa.String(length=240), nullable=False),
        sa.Column("maximum_calls", sa.Integer(), nullable=False),
        sa.Column("maximum_wall_time_ms", sa.Integer(), nullable=False),
        sa.Column("maximum_input_bytes", sa.BigInteger(), nullable=False),
        sa.Column("maximum_output_bytes", sa.BigInteger(), nullable=False),
        sa.Column("maximum_estimated_cost", sa.Numeric(precision=14, scale=6), nullable=True),
        sa.Column(
            "permitted_domains",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column(
            "privacy_rules",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("lifecycle_state", sa.String(length=16), server_default="draft", nullable=False),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "lifecycle_state IN ('draft', 'tested', 'active', 'retired')",
            name=op.f("ck_tool_policy_revisions_tool_policy_lifecycle"),
        ),
        sa.CheckConstraint(
            "revision > 0", name=op.f("ck_tool_policy_revisions_tool_policy_positive_revision")
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_tool_policy_revisions_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tool_policy_revisions")),
        sa.UniqueConstraint(
            "workspace_id",
            "stable_key",
            "revision",
            name=op.f("uq_tool_policy_revisions_workspace_id_stable_key_revision"),
        ),
    )
    op.create_index(
        op.f("ix_tool_policy_revisions_workspace_id"),
        "tool_policy_revisions",
        ["workspace_id"],
        unique=False,
    )
    op.create_table(
        "workspace_members",
        sa.Column("account_id", sa.UUID(), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_workspace_members_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_workspace_members_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workspace_members")),
        sa.UniqueConstraint(
            "workspace_id", "account_id", name=op.f("uq_workspace_members_workspace_id_account_id")
        ),
    )
    op.create_index(
        "ix_workspace_members_account_id", "workspace_members", ["account_id"], unique=False
    )
    op.create_index(
        op.f("ix_workspace_members_workspace_id"),
        "workspace_members",
        ["workspace_id"],
        unique=False,
    )
    op.create_table(
        "audit_events",
        sa.Column("actor_account_id", sa.UUID(), nullable=True),
        sa.Column("device_id", sa.UUID(), nullable=True),
        sa.Column("action", sa.String(length=160), nullable=False),
        sa.Column("subject_type", sa.String(length=80), nullable=False),
        sa.Column("subject_id", sa.UUID(), nullable=True),
        sa.Column("operation_id", sa.UUID(), nullable=True),
        sa.Column(
            "detail", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column("source_ip_hash", sa.LargeBinary(), nullable=True),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["actor_account_id"],
            ["accounts.id"],
            name=op.f("fk_audit_events_actor_account_id_accounts"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["devices.id"],
            name=op.f("fk_audit_events_device_id_devices"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_audit_events_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_events")),
    )
    op.create_index(
        "ix_audit_events_subject", "audit_events", ["subject_type", "subject_id"], unique=False
    )
    op.create_index(
        op.f("ix_audit_events_workspace_id"), "audit_events", ["workspace_id"], unique=False
    )
    op.create_index(
        "ix_audit_events_workspace_occurred",
        "audit_events",
        ["workspace_id", "occurred_at"],
        unique=False,
    )
    op.create_table(
        "auth_sessions",
        sa.Column("account_id", sa.UUID(), nullable=False),
        sa.Column("device_id", sa.UUID(), nullable=True),
        sa.Column("token_hash", sa.LargeBinary(), nullable=False),
        sa.Column("refresh_token_hash", sa.LargeBinary(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_auth_sessions_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["devices.id"],
            name=op.f("fk_auth_sessions_device_id_devices"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_auth_sessions_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_auth_sessions")),
        sa.UniqueConstraint("refresh_token_hash", name=op.f("uq_auth_sessions_refresh_token_hash")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_auth_sessions_token_hash")),
    )
    op.create_index(
        "ix_auth_sessions_account_expires",
        "auth_sessions",
        ["account_id", "expires_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_auth_sessions_workspace_id"), "auth_sessions", ["workspace_id"], unique=False
    )
    op.create_table(
        "book_editions",
        sa.Column("work_id", sa.UUID(), nullable=True),
        sa.Column("title", sa.String(length=1000), nullable=True),
        sa.Column("subtitle", sa.String(length=1000), nullable=True),
        sa.Column("edition_statement", sa.String(length=320), nullable=True),
        sa.Column(
            "languages",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("publisher", sa.String(length=500), nullable=True),
        sa.Column("imprint", sa.String(length=500), nullable=True),
        sa.Column("publication_date_text", sa.String(length=160), nullable=True),
        sa.Column("publication_date", sa.Date(), nullable=True),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("physical_format", sa.String(length=160), nullable=True),
        sa.Column(
            "dimensions",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("series", sa.String(length=500), nullable=True),
        sa.Column("series_volume", sa.String(length=80), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "subjects", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False
        ),
        sa.Column(
            "classifications",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "cover_references",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("metadata_state", sa.String(length=24), server_default="minimal", nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "page_count IS NULL OR page_count >= 0",
            name=op.f("ck_book_editions_book_edition_page_count"),
        ),
        sa.ForeignKeyConstraint(
            ["work_id"],
            ["book_works.id"],
            name=op.f("fk_book_editions_work_id_book_works"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_book_editions_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_book_editions")),
    )
    op.create_index(op.f("ix_book_editions_work_id"), "book_editions", ["work_id"], unique=False)
    op.create_index(
        op.f("ix_book_editions_workspace_id"), "book_editions", ["workspace_id"], unique=False
    )
    op.create_index(
        "ix_book_editions_workspace_title", "book_editions", ["workspace_id", "title"], unique=False
    )
    op.create_table(
        "model_endpoints",
        sa.Column("connection_id", sa.UUID(), nullable=False),
        sa.Column("provider_model_id", sa.String(length=500), nullable=False),
        sa.Column("display_alias", sa.String(length=160), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("api_dialect", sa.String(length=80), nullable=False),
        sa.Column("lifecycle_state", sa.String(length=16), server_default="draft", nullable=False),
        sa.Column("context_limit", sa.Integer(), nullable=True),
        sa.Column("output_limit", sa.Integer(), nullable=True),
        sa.Column(
            "pricing", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column(
            "rate_limits",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "reasoning_mapping",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "default_parameters",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "lifecycle_state IN ('draft', 'tested', 'active', 'retired')",
            name=op.f("ck_model_endpoints_model_endpoint_lifecycle"),
        ),
        sa.CheckConstraint(
            "revision > 0", name=op.f("ck_model_endpoints_model_endpoint_positive_revision")
        ),
        sa.ForeignKeyConstraint(
            ["connection_id"],
            ["provider_connections.id"],
            name=op.f("fk_model_endpoints_connection_id_provider_connections"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_model_endpoints_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_endpoints")),
        sa.UniqueConstraint(
            "workspace_id",
            "display_alias",
            "revision",
            name=op.f("uq_model_endpoints_workspace_id_display_alias_revision"),
        ),
    )
    op.create_index(
        op.f("ix_model_endpoints_workspace_id"), "model_endpoints", ["workspace_id"], unique=False
    )
    op.create_table(
        "nodes",
        sa.Column("parent_id", sa.UUID(), nullable=True),
        sa.Column("kind_id", sa.UUID(), nullable=False),
        sa.Column("created_by_account_id", sa.UUID(), nullable=False),
        sa.Column("provisional_name", sa.String(length=320), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("record_state", sa.String(length=24), server_default="captured", nullable=False),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column(
            "properties",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("last_confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "record_state IN ('captured', 'enriching', 'ready', 'needs_review', 'archived')",
            name=op.f("ck_nodes_node_record_state"),
        ),
        sa.CheckConstraint(
            "parent_id IS NULL OR parent_id <> id", name=op.f("ck_nodes_node_not_own_parent")
        ),
        sa.CheckConstraint("version > 0", name=op.f("ck_nodes_node_positive_version")),
        sa.ForeignKeyConstraint(
            ["created_by_account_id"],
            ["accounts.id"],
            name=op.f("fk_nodes_created_by_account_id_accounts"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "kind_id"],
            ["node_kinds.workspace_id", "node_kinds.id"],
            name=op.f("fk_nodes_workspace_id_kind_id_node_kinds"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "parent_id"],
            ["nodes.workspace_id", "nodes.id"],
            name=op.f("fk_nodes_workspace_id_parent_id_nodes"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_nodes_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_nodes")),
        sa.UniqueConstraint("workspace_id", "id", name=op.f("uq_nodes_workspace_id_id")),
    )
    op.create_index(op.f("ix_nodes_workspace_id"), "nodes", ["workspace_id"], unique=False)
    op.create_index("ix_nodes_workspace_kind", "nodes", ["workspace_id", "kind_id"], unique=False)
    op.create_index(
        "ix_nodes_workspace_parent", "nodes", ["workspace_id", "parent_id"], unique=False
    )
    op.create_index(
        "ix_nodes_workspace_state", "nodes", ["workspace_id", "record_state"], unique=False
    )
    op.create_table(
        "processing_profile_revisions",
        sa.Column("profile_id", sa.UUID(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("execution_policy", sa.String(length=24), nullable=False),
        sa.Column("lifecycle_state", sa.String(length=16), server_default="draft", nullable=False),
        sa.Column(
            "resource_policy",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "execution_policy IN ('unified', 'decomposed', 'adaptive')",
            name=op.f("ck_processing_profile_revisions_processing_profile_execution_policy"),
        ),
        sa.CheckConstraint(
            "lifecycle_state IN ('draft', 'tested', 'active', 'retired')",
            name=op.f("ck_processing_profile_revisions_processing_profile_lifecycle"),
        ),
        sa.CheckConstraint(
            "revision > 0",
            name=op.f("ck_processing_profile_revisions_processing_profile_positive_revision"),
        ),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            ["processing_profiles.id"],
            name=op.f("fk_processing_profile_revisions_profile_id_processing_profiles"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_processing_profile_revisions_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_processing_profile_revisions")),
        sa.UniqueConstraint(
            "profile_id",
            "revision",
            name=op.f("uq_processing_profile_revisions_profile_id_revision"),
        ),
    )
    op.create_index(
        op.f("ix_processing_profile_revisions_workspace_id"),
        "processing_profile_revisions",
        ["workspace_id"],
        unique=False,
    )
    op.create_table(
        "taxon_attributes",
        sa.Column("taxon_id", sa.UUID(), nullable=False),
        sa.Column("attribute_definition_id", sa.UUID(), nullable=False),
        sa.Column("importance", sa.Integer(), nullable=False),
        sa.Column("inherited", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("required", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["attribute_definition_id"],
            ["attribute_definitions.id"],
            name=op.f("fk_taxon_attributes_attribute_definition_id_attribute_definitions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["taxon_id"],
            ["taxons.id"],
            name=op.f("fk_taxon_attributes_taxon_id_taxons"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_taxon_attributes_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "taxon_id", "attribute_definition_id", name=op.f("pk_taxon_attributes")
        ),
    )
    op.create_index(
        op.f("ix_taxon_attributes_workspace_id"), "taxon_attributes", ["workspace_id"], unique=False
    )
    op.create_table(
        "tool_policy_grants",
        sa.Column("policy_revision_id", sa.UUID(), nullable=False),
        sa.Column("tool_definition_revision_id", sa.UUID(), nullable=False),
        sa.Column("tool_connection_id", sa.UUID(), nullable=True),
        sa.Column("execution_mode", sa.String(length=24), server_default="denied", nullable=False),
        sa.Column(
            "overrides",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "execution_mode IN ('automatic', 'explicit_request', 'test_lab_only', 'denied')",
            name=op.f("ck_tool_policy_grants_tool_grant_execution_mode"),
        ),
        sa.ForeignKeyConstraint(
            ["policy_revision_id"],
            ["tool_policy_revisions.id"],
            name=op.f("fk_tool_policy_grants_policy_revision_id_tool_policy_revisions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tool_connection_id"],
            ["tool_connections.id"],
            name=op.f("fk_tool_policy_grants_tool_connection_id_tool_connections"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tool_definition_revision_id"],
            ["tool_definition_revisions.id"],
            name=op.f(
                "fk_tool_policy_grants_tool_definition_revision_id_tool_definition_revisions"
            ),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_tool_policy_grants_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "policy_revision_id", "tool_definition_revision_id", name=op.f("pk_tool_policy_grants")
        ),
    )
    op.create_index(
        op.f("ix_tool_policy_grants_workspace_id"),
        "tool_policy_grants",
        ["workspace_id"],
        unique=False,
    )
    op.create_table(
        "book_edition_contributors",
        sa.Column("edition_id", sa.UUID(), nullable=False),
        sa.Column("contributor_id", sa.UUID(), nullable=False),
        sa.Column("role", sa.String(length=80), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("credited_as", sa.String(length=500), nullable=True),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "position >= 0", name=op.f("ck_book_edition_contributors_book_contributor_position")
        ),
        sa.ForeignKeyConstraint(
            ["contributor_id"],
            ["book_contributors.id"],
            name=op.f("fk_book_edition_contributors_contributor_id_book_contributors"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["edition_id"],
            ["book_editions.id"],
            name=op.f("fk_book_edition_contributors_edition_id_book_editions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_book_edition_contributors_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "edition_id",
            "contributor_id",
            "role",
            "position",
            name=op.f("pk_book_edition_contributors"),
        ),
    )
    op.create_index(
        op.f("ix_book_edition_contributors_workspace_id"),
        "book_edition_contributors",
        ["workspace_id"],
        unique=False,
    )
    op.create_table(
        "capability_declarations",
        sa.Column("endpoint_id", sa.UUID(), nullable=False),
        sa.Column("capability_key", sa.String(length=160), nullable=False),
        sa.Column("declared_value", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("observed_value", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("effective_value", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("administrator_override", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("test_status", sa.String(length=20), server_default="untested", nullable=False),
        sa.Column("last_verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "test_detail",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "test_status IN ('untested', 'passed', 'failed', 'inconclusive')",
            name=op.f("ck_capability_declarations_capability_test_status"),
        ),
        sa.ForeignKeyConstraint(
            ["endpoint_id"],
            ["model_endpoints.id"],
            name=op.f("fk_capability_declarations_endpoint_id_model_endpoints"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_capability_declarations_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_capability_declarations")),
        sa.UniqueConstraint(
            "endpoint_id",
            "capability_key",
            name=op.f("uq_capability_declarations_endpoint_id_capability_key"),
        ),
    )
    op.create_index(
        op.f("ix_capability_declarations_workspace_id"),
        "capability_declarations",
        ["workspace_id"],
        unique=False,
    )
    op.create_table(
        "catalogue_documents",
        sa.Column("node_id", sa.UUID(), nullable=False),
        sa.Column("source_version", sa.Integer(), nullable=False),
        sa.Column("parent_id", sa.UUID(), nullable=True),
        sa.Column("kind_key", sa.String(length=80), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "breadcrumb",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column(
            "taxonomy_paths",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column(
            "attributes",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "tags", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False
        ),
        sa.Column(
            "bibliographic",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("evidence_text", sa.Text(), server_default="", nullable=False),
        sa.Column("representative_media_id", sa.UUID(), nullable=True),
        sa.Column("review_state", sa.String(length=24), nullable=False),
        sa.Column("search_vector", postgresql.TSVECTOR(), nullable=True),
        sa.Column(
            "projected_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["node_id"],
            ["nodes.id"],
            name=op.f("fk_catalogue_documents_node_id_nodes"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["parent_id"],
            ["nodes.id"],
            name=op.f("fk_catalogue_documents_parent_id_nodes"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["representative_media_id"],
            ["media_assets.id"],
            name=op.f("fk_catalogue_documents_representative_media_id_media_assets"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_catalogue_documents_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_catalogue_documents")),
        sa.UniqueConstraint(
            "workspace_id", "node_id", name=op.f("uq_catalogue_documents_workspace_id_node_id")
        ),
    )
    op.create_index(
        "ix_catalogue_documents_parent",
        "catalogue_documents",
        ["workspace_id", "parent_id"],
        unique=False,
    )
    op.create_index(
        "ix_catalogue_documents_search_vector",
        "catalogue_documents",
        ["search_vector"],
        unique=False,
        postgresql_using="gin",
    )
    op.create_index(
        "ix_catalogue_documents_title_trgm",
        "catalogue_documents",
        ["title"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"title": "gin_trgm_ops"},
    )
    op.create_index(
        op.f("ix_catalogue_documents_workspace_id"),
        "catalogue_documents",
        ["workspace_id"],
        unique=False,
    )
    op.create_table(
        "containment_events",
        sa.Column("node_id", sa.UUID(), nullable=False),
        sa.Column("previous_parent_id", sa.UUID(), nullable=True),
        sa.Column("new_parent_id", sa.UUID(), nullable=True),
        sa.Column("actor_account_id", sa.UUID(), nullable=False),
        sa.Column("device_id", sa.UUID(), nullable=True),
        sa.Column("operation_id", sa.UUID(), nullable=False),
        sa.Column("node_version", sa.Integer(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("reason", sa.String(length=320), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["actor_account_id"],
            ["accounts.id"],
            name=op.f("fk_containment_events_actor_account_id_accounts"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["devices.id"],
            name=op.f("fk_containment_events_device_id_devices"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["new_parent_id"],
            ["nodes.id"],
            name=op.f("fk_containment_events_new_parent_id_nodes"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["node_id"],
            ["nodes.id"],
            name=op.f("fk_containment_events_node_id_nodes"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["previous_parent_id"],
            ["nodes.id"],
            name=op.f("fk_containment_events_previous_parent_id_nodes"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_containment_events_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_containment_events")),
        sa.UniqueConstraint(
            "workspace_id",
            "operation_id",
            name=op.f("uq_containment_events_workspace_id_operation_id"),
        ),
    )
    op.create_index(
        "ix_containment_events_node_occurred",
        "containment_events",
        ["node_id", "occurred_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_containment_events_workspace_id"),
        "containment_events",
        ["workspace_id"],
        unique=False,
    )
    op.create_table(
        "embedding_model_revisions",
        sa.Column("stable_key", sa.String(length=160), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("endpoint_id", sa.UUID(), nullable=True),
        sa.Column("model_identifier", sa.String(length=500), nullable=False),
        sa.Column("modality", sa.String(length=24), nullable=False),
        sa.Column("dimensions", sa.Integer(), nullable=False),
        sa.Column("normalized", sa.Boolean(), nullable=False),
        sa.Column("distance_metric", sa.String(length=24), nullable=False),
        sa.Column(
            "license_metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("active_generation", sa.Integer(), nullable=True),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "distance_metric IN ('cosine', 'inner_product', 'l2')",
            name=op.f("ck_embedding_model_revisions_embedding_distance_metric"),
        ),
        sa.CheckConstraint(
            "modality IN ('text', 'image', 'multimodal')",
            name=op.f("ck_embedding_model_revisions_embedding_model_modality"),
        ),
        sa.CheckConstraint(
            "dimensions > 0", name=op.f("ck_embedding_model_revisions_embedding_dimensions")
        ),
        sa.CheckConstraint(
            "revision > 0",
            name=op.f("ck_embedding_model_revisions_embedding_model_positive_revision"),
        ),
        sa.ForeignKeyConstraint(
            ["endpoint_id"],
            ["model_endpoints.id"],
            name=op.f("fk_embedding_model_revisions_endpoint_id_model_endpoints"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_embedding_model_revisions_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_embedding_model_revisions")),
        sa.UniqueConstraint(
            "workspace_id",
            "stable_key",
            "revision",
            name=op.f("uq_embedding_model_revisions_workspace_id_stable_key_revision"),
        ),
    )
    op.create_index(
        op.f("ix_embedding_model_revisions_workspace_id"),
        "embedding_model_revisions",
        ["workspace_id"],
        unique=False,
    )
    op.create_table(
        "ingestion_batches",
        sa.Column("client_operation_id", sa.UUID(), nullable=False),
        sa.Column("created_by_account_id", sa.UUID(), nullable=False),
        sa.Column("device_id", sa.UUID(), nullable=True),
        sa.Column("destination_node_id", sa.UUID(), nullable=True),
        sa.Column("processing_profile_revision_id", sa.UUID(), nullable=True),
        sa.Column("mode", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=24), server_default="draft", nullable=False),
        sa.Column("title", sa.String(length=320), nullable=True),
        sa.Column(
            "manifest", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "status IN ('draft', 'accepting', 'accepted', 'processing', 'completed', 'partially_failed', 'cancelled')",
            name=op.f("ck_ingestion_batches_ingestion_batch_status"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by_account_id"],
            ["accounts.id"],
            name=op.f("fk_ingestion_batches_created_by_account_id_accounts"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["destination_node_id"],
            ["nodes.id"],
            name=op.f("fk_ingestion_batches_destination_node_id_nodes"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["devices.id"],
            name=op.f("fk_ingestion_batches_device_id_devices"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["processing_profile_revision_id"],
            ["processing_profile_revisions.id"],
            name=op.f(
                "fk_ingestion_batches_processing_profile_revision_id_processing_profile_revisions"
            ),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_ingestion_batches_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ingestion_batches")),
        sa.UniqueConstraint(
            "workspace_id",
            "client_operation_id",
            name=op.f("uq_ingestion_batches_workspace_id_client_operation_id"),
        ),
    )
    op.create_index(
        op.f("ix_ingestion_batches_workspace_id"),
        "ingestion_batches",
        ["workspace_id"],
        unique=False,
    )
    op.create_index(
        "ix_ingestion_batches_workspace_status",
        "ingestion_batches",
        ["workspace_id", "status"],
        unique=False,
    )
    op.create_table(
        "labels",
        sa.Column("node_id", sa.UUID(), nullable=True),
        sa.Column("token", sa.UUID(), nullable=False),
        sa.Column("human_code", sa.String(length=32), nullable=False),
        sa.Column("payload_version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("template_revision", sa.String(length=80), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="active", nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint("status IN ('active', 'revoked')", name=op.f("ck_labels_label_status")),
        sa.ForeignKeyConstraint(
            ["node_id"], ["nodes.id"], name=op.f("fk_labels_node_id_nodes"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_labels_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_labels")),
        sa.UniqueConstraint("token", name=op.f("uq_labels_token")),
        sa.UniqueConstraint(
            "workspace_id", "human_code", name=op.f("uq_labels_workspace_id_human_code")
        ),
    )
    op.create_index(op.f("ix_labels_node_id"), "labels", ["node_id"], unique=False)
    op.create_index(op.f("ix_labels_workspace_id"), "labels", ["workspace_id"], unique=False)
    op.create_index(
        "uq_labels_active_node",
        "labels",
        ["node_id"],
        unique=True,
        postgresql_where=sa.text("status = 'active'"),
    )
    op.create_table(
        "model_role_revisions",
        sa.Column("role_id", sa.UUID(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("primary_endpoint_id", sa.UUID(), nullable=False),
        sa.Column(
            "fallback_endpoint_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("lifecycle_state", sa.String(length=16), server_default="draft", nullable=False),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "lifecycle_state IN ('draft', 'tested', 'active', 'retired')",
            name=op.f("ck_model_role_revisions_model_role_lifecycle"),
        ),
        sa.CheckConstraint(
            "revision > 0", name=op.f("ck_model_role_revisions_model_role_positive_revision")
        ),
        sa.ForeignKeyConstraint(
            ["primary_endpoint_id"],
            ["model_endpoints.id"],
            name=op.f("fk_model_role_revisions_primary_endpoint_id_model_endpoints"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["role_id"],
            ["model_roles.id"],
            name=op.f("fk_model_role_revisions_role_id_model_roles"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_model_role_revisions_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_role_revisions")),
        sa.UniqueConstraint(
            "role_id", "revision", name=op.f("uq_model_role_revisions_role_id_revision")
        ),
    )
    op.create_index(
        op.f("ix_model_role_revisions_workspace_id"),
        "model_role_revisions",
        ["workspace_id"],
        unique=False,
    )
    op.create_table(
        "node_tags",
        sa.Column("node_id", sa.UUID(), nullable=False),
        sa.Column("tag_id", sa.UUID(), nullable=False),
        sa.Column("source_kind", sa.String(length=32), nullable=False),
        sa.Column("review_state", sa.String(length=20), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["node_id"], ["nodes.id"], name=op.f("fk_node_tags_node_id_nodes"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["tag_id"], ["tags.id"], name=op.f("fk_node_tags_tag_id_tags"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_node_tags_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("node_id", "tag_id", name=op.f("pk_node_tags")),
    )
    op.create_index(op.f("ix_node_tags_workspace_id"), "node_tags", ["workspace_id"], unique=False)
    op.create_table(
        "observations",
        sa.Column("node_id", sa.UUID(), nullable=True),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("raw_user_text", sa.Text(), nullable=True),
        sa.Column("barcode_value", sa.String(length=512), nullable=True),
        sa.Column("device_id", sa.UUID(), nullable=True),
        sa.Column("actor_account_id", sa.UUID(), nullable=False),
        sa.Column("client_operation_id", sa.UUID(), nullable=False),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "source_metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "kind IN ('photo', 'audio', 'note', 'barcode', 'scan', 'import', 'mixed')",
            name=op.f("ck_observations_observation_kind"),
        ),
        sa.ForeignKeyConstraint(
            ["actor_account_id"],
            ["accounts.id"],
            name=op.f("fk_observations_actor_account_id_accounts"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["devices.id"],
            name=op.f("fk_observations_device_id_devices"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["node_id"],
            ["nodes.id"],
            name=op.f("fk_observations_node_id_nodes"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_observations_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_observations")),
        sa.UniqueConstraint(
            "workspace_id",
            "client_operation_id",
            name=op.f("uq_observations_workspace_id_client_operation_id"),
        ),
        sa.UniqueConstraint("workspace_id", "id", name=op.f("uq_observations_workspace_id_id")),
    )
    op.create_index(
        "ix_observations_node_received", "observations", ["node_id", "received_at"], unique=False
    )
    op.create_index(
        op.f("ix_observations_workspace_id"), "observations", ["workspace_id"], unique=False
    )
    op.create_table(
        "embeddings",
        sa.Column("model_revision_id", sa.UUID(), nullable=False),
        sa.Column("node_id", sa.UUID(), nullable=True),
        sa.Column("media_asset_id", sa.UUID(), nullable=True),
        sa.Column("source_checksum", sa.String(length=64), nullable=False),
        sa.Column("vector", Vector(), nullable=False),
        sa.Column("index_generation", sa.Integer(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "num_nonnulls(node_id, media_asset_id) = 1",
            name=op.f("ck_embeddings_embedding_one_subject"),
        ),
        sa.CheckConstraint(
            "octet_length(source_checksum) = 64",
            name=op.f("ck_embeddings_embedding_checksum_length"),
        ),
        sa.ForeignKeyConstraint(
            ["media_asset_id"],
            ["media_assets.id"],
            name=op.f("fk_embeddings_media_asset_id_media_assets"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["model_revision_id"],
            ["embedding_model_revisions.id"],
            name=op.f("fk_embeddings_model_revision_id_embedding_model_revisions"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["node_id"], ["nodes.id"], name=op.f("fk_embeddings_node_id_nodes"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_embeddings_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_embeddings")),
        sa.UniqueConstraint(
            "model_revision_id",
            "node_id",
            "media_asset_id",
            "source_checksum",
            "index_generation",
            name=op.f(
                "uq_embeddings_model_revision_id_node_id_media_asset_id_source_checksum_index_generation"
            ),
        ),
    )
    op.create_index(
        "ix_embeddings_media", "embeddings", ["media_asset_id", "model_revision_id"], unique=False
    )
    op.create_index(
        "ix_embeddings_node", "embeddings", ["node_id", "model_revision_id"], unique=False
    )
    op.create_index(
        op.f("ix_embeddings_workspace_id"), "embeddings", ["workspace_id"], unique=False
    )
    op.create_table(
        "ingestion_entries",
        sa.Column("batch_id", sa.UUID(), nullable=False),
        sa.Column("client_entry_id", sa.UUID(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("entry_type", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=24), server_default="draft", nullable=False),
        sa.Column("destination_node_id", sa.UUID(), nullable=True),
        sa.Column("node_id", sa.UUID(), nullable=True),
        sa.Column("observation_id", sa.UUID(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column(
            "source_manifest",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("error_code", sa.String(length=120), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "status IN ('draft', 'uploading', 'accepted', 'queued', 'processing', 'completed', 'needs_review', 'failed', 'cancelled')",
            name=op.f("ck_ingestion_entries_ingestion_entry_status"),
        ),
        sa.ForeignKeyConstraint(
            ["batch_id"],
            ["ingestion_batches.id"],
            name=op.f("fk_ingestion_entries_batch_id_ingestion_batches"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["destination_node_id"],
            ["nodes.id"],
            name=op.f("fk_ingestion_entries_destination_node_id_nodes"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["node_id"],
            ["nodes.id"],
            name=op.f("fk_ingestion_entries_node_id_nodes"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["observation_id"],
            ["observations.id"],
            name=op.f("fk_ingestion_entries_observation_id_observations"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_ingestion_entries_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ingestion_entries")),
        sa.UniqueConstraint(
            "batch_id",
            "client_entry_id",
            name=op.f("uq_ingestion_entries_batch_id_client_entry_id"),
        ),
    )
    op.create_index(
        "ix_ingestion_entries_batch_position",
        "ingestion_entries",
        ["batch_id", "position"],
        unique=False,
    )
    op.create_index(
        op.f("ix_ingestion_entries_workspace_id"),
        "ingestion_entries",
        ["workspace_id"],
        unique=False,
    )
    op.create_table(
        "observation_media",
        sa.Column("observation_id", sa.UUID(), nullable=False),
        sa.Column("media_asset_id", sa.UUID(), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["workspace_id", "media_asset_id"],
            ["media_assets.workspace_id", "media_assets.id"],
            name=op.f("fk_observation_media_workspace_id_media_asset_id_media_assets"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "observation_id"],
            ["observations.workspace_id", "observations.id"],
            name=op.f("fk_observation_media_workspace_id_observation_id_observations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_observation_media_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "observation_id", "media_asset_id", name=op.f("pk_observation_media")
        ),
        sa.UniqueConstraint(
            "observation_id", "position", name=op.f("uq_observation_media_observation_id_position")
        ),
    )
    op.create_index(
        op.f("ix_observation_media_workspace_id"),
        "observation_media",
        ["workspace_id"],
        unique=False,
    )
    op.create_table(
        "processing_stage_revisions",
        sa.Column("profile_revision_id", sa.UUID(), nullable=False),
        sa.Column("role_revision_id", sa.UUID(), nullable=False),
        sa.Column("tool_policy_revision_id", sa.UUID(), nullable=True),
        sa.Column("stable_key", sa.String(length=160), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("reasoning_preset", sa.String(length=24), nullable=False),
        sa.Column("prompt_revision", sa.String(length=80), nullable=False),
        sa.Column("schema_revision", sa.String(length=80), nullable=False),
        sa.Column("timeout_seconds", sa.Integer(), nullable=False),
        sa.Column("maximum_attempts", sa.Integer(), nullable=False),
        sa.Column(
            "stage_policy",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "maximum_attempts > 0",
            name=op.f("ck_processing_stage_revisions_processing_stage_attempts"),
        ),
        sa.CheckConstraint(
            "position >= 0", name=op.f("ck_processing_stage_revisions_processing_stage_position")
        ),
        sa.ForeignKeyConstraint(
            ["profile_revision_id"],
            ["processing_profile_revisions.id"],
            name=op.f(
                "fk_processing_stage_revisions_profile_revision_id_processing_profile_revisions"
            ),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["role_revision_id"],
            ["model_role_revisions.id"],
            name=op.f("fk_processing_stage_revisions_role_revision_id_model_role_revisions"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tool_policy_revision_id"],
            ["tool_policy_revisions.id"],
            name=op.f(
                "fk_processing_stage_revisions_tool_policy_revision_id_tool_policy_revisions"
            ),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_processing_stage_revisions_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_processing_stage_revisions")),
        sa.UniqueConstraint(
            "profile_revision_id",
            "position",
            name=op.f("uq_processing_stage_revisions_profile_revision_id_position"),
        ),
    )
    op.create_index(
        op.f("ix_processing_stage_revisions_workspace_id"),
        "processing_stage_revisions",
        ["workspace_id"],
        unique=False,
    )
    op.create_table(
        "processing_runs",
        sa.Column("profile_revision_id", sa.UUID(), nullable=False),
        sa.Column("observation_id", sa.UUID(), nullable=True),
        sa.Column("ingestion_entry_id", sa.UUID(), nullable=True),
        sa.Column("requested_by_account_id", sa.UUID(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=200), nullable=False),
        sa.Column("state", sa.String(length=24), server_default="pending", nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column(
            "input_manifest",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failure_code", sa.String(length=120), nullable=True),
        sa.Column("failure_detail", sa.Text(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "state IN ('pending', 'runnable', 'running', 'succeeded', 'partially_succeeded', 'retry_wait', 'needs_review', 'failed_permanent', 'cancelled', 'superseded')",
            name=op.f("ck_processing_runs_processing_run_state"),
        ),
        sa.ForeignKeyConstraint(
            ["ingestion_entry_id"],
            ["ingestion_entries.id"],
            name=op.f("fk_processing_runs_ingestion_entry_id_ingestion_entries"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["observation_id"],
            ["observations.id"],
            name=op.f("fk_processing_runs_observation_id_observations"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["profile_revision_id"],
            ["processing_profile_revisions.id"],
            name=op.f("fk_processing_runs_profile_revision_id_processing_profile_revisions"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["requested_by_account_id"],
            ["accounts.id"],
            name=op.f("fk_processing_runs_requested_by_account_id_accounts"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_processing_runs_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_processing_runs")),
        sa.UniqueConstraint(
            "workspace_id",
            "idempotency_key",
            name=op.f("uq_processing_runs_workspace_id_idempotency_key"),
        ),
    )
    op.create_index(
        op.f("ix_processing_runs_workspace_id"), "processing_runs", ["workspace_id"], unique=False
    )
    op.create_index(
        "ix_processing_runs_workspace_state",
        "processing_runs",
        ["workspace_id", "state"],
        unique=False,
    )
    op.create_table(
        "stage_tasks",
        sa.Column("stage_revision_id", sa.UUID(), nullable=False),
        sa.Column("task_contract_revision_id", sa.UUID(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["stage_revision_id"],
            ["processing_stage_revisions.id"],
            name=op.f("fk_stage_tasks_stage_revision_id_processing_stage_revisions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["task_contract_revision_id"],
            ["task_contract_revisions.id"],
            name=op.f("fk_stage_tasks_task_contract_revision_id_task_contract_revisions"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_stage_tasks_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "stage_revision_id", "task_contract_revision_id", name=op.f("pk_stage_tasks")
        ),
    )
    op.create_index(
        op.f("ix_stage_tasks_workspace_id"), "stage_tasks", ["workspace_id"], unique=False
    )
    op.create_table(
        "upload_sessions",
        sa.Column("client_upload_id", sa.UUID(), nullable=False),
        sa.Column("ingestion_entry_id", sa.UUID(), nullable=True),
        sa.Column("media_asset_id", sa.UUID(), nullable=True),
        sa.Column("expected_sha256", sa.String(length=64), nullable=False),
        sa.Column("expected_size", sa.BigInteger(), nullable=False),
        sa.Column("committed_size", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("mime_type", sa.String(length=255), nullable=False),
        sa.Column("temporary_storage_key", sa.String(length=1024), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="pending", nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("committed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'uploading', 'verifying', 'committed', 'rejected', 'expired')",
            name=op.f("ck_upload_sessions_upload_status"),
        ),
        sa.CheckConstraint(
            "committed_size <= expected_size",
            name=op.f("ck_upload_sessions_upload_progress_within_size"),
        ),
        sa.CheckConstraint(
            "committed_size >= 0", name=op.f("ck_upload_sessions_upload_committed_size")
        ),
        sa.CheckConstraint(
            "expected_size >= 0", name=op.f("ck_upload_sessions_upload_expected_size")
        ),
        sa.CheckConstraint(
            "octet_length(expected_sha256) = 64",
            name=op.f("ck_upload_sessions_upload_sha256_hex_length"),
        ),
        sa.ForeignKeyConstraint(
            ["ingestion_entry_id"],
            ["ingestion_entries.id"],
            name=op.f("fk_upload_sessions_ingestion_entry_id_ingestion_entries"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["media_asset_id"],
            ["media_assets.id"],
            name=op.f("fk_upload_sessions_media_asset_id_media_assets"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_upload_sessions_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_upload_sessions")),
        sa.UniqueConstraint(
            "temporary_storage_key", name=op.f("uq_upload_sessions_temporary_storage_key")
        ),
        sa.UniqueConstraint(
            "workspace_id",
            "client_upload_id",
            name=op.f("uq_upload_sessions_workspace_id_client_upload_id"),
        ),
    )
    op.create_index(
        "ix_upload_sessions_expiry", "upload_sessions", ["status", "expires_at"], unique=False
    )
    op.create_index(
        op.f("ix_upload_sessions_workspace_id"), "upload_sessions", ["workspace_id"], unique=False
    )
    op.create_table(
        "stage_runs",
        sa.Column("processing_run_id", sa.UUID(), nullable=False),
        sa.Column("stage_revision_id", sa.UUID(), nullable=False),
        sa.Column("endpoint_id", sa.UUID(), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(length=24), server_default="pending", nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=200), nullable=False),
        sa.Column(
            "available_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("latency_ms", sa.BigInteger(), nullable=True),
        sa.Column(
            "usage", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column("estimated_cost", sa.Numeric(precision=14, scale=6), nullable=True),
        sa.Column(
            "validation_report",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("failure_code", sa.String(length=120), nullable=True),
        sa.Column("failure_detail", sa.Text(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "state IN ('pending', 'runnable', 'running', 'succeeded', 'partially_succeeded', 'retry_wait', 'needs_review', 'failed_permanent', 'cancelled', 'superseded')",
            name=op.f("ck_stage_runs_stage_run_state"),
        ),
        sa.CheckConstraint("attempt > 0", name=op.f("ck_stage_runs_stage_run_positive_attempt")),
        sa.ForeignKeyConstraint(
            ["endpoint_id"],
            ["model_endpoints.id"],
            name=op.f("fk_stage_runs_endpoint_id_model_endpoints"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["processing_run_id"],
            ["processing_runs.id"],
            name=op.f("fk_stage_runs_processing_run_id_processing_runs"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["stage_revision_id"],
            ["processing_stage_revisions.id"],
            name=op.f("fk_stage_runs_stage_revision_id_processing_stage_revisions"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_stage_runs_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stage_runs")),
        sa.UniqueConstraint("idempotency_key", name=op.f("uq_stage_runs_idempotency_key")),
        sa.UniqueConstraint(
            "processing_run_id",
            "stage_revision_id",
            "attempt",
            name=op.f("uq_stage_runs_processing_run_id_stage_revision_id_attempt"),
        ),
    )
    op.create_index(
        "ix_stage_runs_runnable", "stage_runs", ["state", "available_at", "priority"], unique=False
    )
    op.create_index(
        op.f("ix_stage_runs_workspace_id"), "stage_runs", ["workspace_id"], unique=False
    )
    op.create_table(
        "artifacts",
        sa.Column("stage_run_id", sa.UUID(), nullable=False),
        sa.Column("artifact_type", sa.String(length=160), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("content", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("content_checksum", sa.String(length=64), nullable=False),
        sa.Column("schema_revision", sa.String(length=80), nullable=False),
        sa.Column("is_valid", sa.Boolean(), nullable=False),
        sa.Column(
            "validation_report",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "octet_length(content_checksum) = 64",
            name=op.f("ck_artifacts_artifact_checksum_length"),
        ),
        sa.CheckConstraint("revision > 0", name=op.f("ck_artifacts_artifact_positive_revision")),
        sa.ForeignKeyConstraint(
            ["stage_run_id"],
            ["stage_runs.id"],
            name=op.f("fk_artifacts_stage_run_id_stage_runs"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_artifacts_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_artifacts")),
        sa.UniqueConstraint(
            "stage_run_id",
            "artifact_type",
            "revision",
            name=op.f("uq_artifacts_stage_run_id_artifact_type_revision"),
        ),
    )
    op.create_index(op.f("ix_artifacts_workspace_id"), "artifacts", ["workspace_id"], unique=False)
    op.create_table(
        "node_attribute_values",
        sa.Column("node_id", sa.UUID(), nullable=False),
        sa.Column("attribute_definition_id", sa.UUID(), nullable=False),
        sa.Column("value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("normalized_text", sa.Text(), nullable=True),
        sa.Column("numeric_value", sa.Numeric(), nullable=True),
        sa.Column("boolean_value", sa.Boolean(), nullable=True),
        sa.Column("date_value", sa.Date(), nullable=True),
        sa.Column("unit", sa.String(length=40), nullable=True),
        sa.Column("source_kind", sa.String(length=32), nullable=False),
        sa.Column("confidence", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("review_state", sa.String(length=20), server_default="proposed", nullable=False),
        sa.Column("evidence_observation_id", sa.UUID(), nullable=True),
        sa.Column("stage_run_id", sa.UUID(), nullable=True),
        sa.Column("supersedes_id", sa.UUID(), nullable=True),
        sa.Column("is_current", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "review_state IN ('proposed', 'accepted', 'edited', 'rejected', 'superseded')",
            name=op.f("ck_node_attribute_values_node_attribute_review_state"),
        ),
        sa.CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name=op.f("ck_node_attribute_values_node_attribute_confidence"),
        ),
        sa.ForeignKeyConstraint(
            ["attribute_definition_id"],
            ["attribute_definitions.id"],
            name=op.f("fk_node_attribute_values_attribute_definition_id_attribute_definitions"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["evidence_observation_id"],
            ["observations.id"],
            name=op.f("fk_node_attribute_values_evidence_observation_id_observations"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["node_id"],
            ["nodes.id"],
            name=op.f("fk_node_attribute_values_node_id_nodes"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["stage_run_id"],
            ["stage_runs.id"],
            name=op.f("fk_node_attribute_values_stage_run_id_stage_runs"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["supersedes_id"],
            ["node_attribute_values.id"],
            name=op.f("fk_node_attribute_values_supersedes_id_node_attribute_values"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_node_attribute_values_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_node_attribute_values")),
    )
    op.create_index(
        "ix_node_attribute_normalized_text",
        "node_attribute_values",
        ["normalized_text"],
        unique=False,
    )
    op.create_index(
        "ix_node_attribute_number", "node_attribute_values", ["numeric_value"], unique=False
    )
    op.create_index(
        op.f("ix_node_attribute_values_workspace_id"),
        "node_attribute_values",
        ["workspace_id"],
        unique=False,
    )
    op.create_index(
        "uq_node_attribute_current",
        "node_attribute_values",
        ["node_id", "attribute_definition_id"],
        unique=True,
        postgresql_where=sa.text("is_current"),
    )
    op.create_table(
        "node_book_bindings",
        sa.Column("node_id", sa.UUID(), nullable=False),
        sa.Column("edition_id", sa.UUID(), nullable=False),
        sa.Column("source_kind", sa.String(length=32), nullable=False),
        sa.Column("confidence", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("review_state", sa.String(length=20), nullable=False),
        sa.Column("evidence_observation_id", sa.UUID(), nullable=True),
        sa.Column("stage_run_id", sa.UUID(), nullable=True),
        sa.Column("supersedes_id", sa.UUID(), nullable=True),
        sa.Column("is_current", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "review_state IN ('proposed', 'accepted', 'edited', 'rejected', 'superseded')",
            name=op.f("ck_node_book_bindings_book_binding_review_state"),
        ),
        sa.CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name=op.f("ck_node_book_bindings_book_binding_confidence"),
        ),
        sa.ForeignKeyConstraint(
            ["edition_id"],
            ["book_editions.id"],
            name=op.f("fk_node_book_bindings_edition_id_book_editions"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["evidence_observation_id"],
            ["observations.id"],
            name=op.f("fk_node_book_bindings_evidence_observation_id_observations"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["node_id"],
            ["nodes.id"],
            name=op.f("fk_node_book_bindings_node_id_nodes"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["stage_run_id"],
            ["stage_runs.id"],
            name=op.f("fk_node_book_bindings_stage_run_id_stage_runs"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["supersedes_id"],
            ["node_book_bindings.id"],
            name=op.f("fk_node_book_bindings_supersedes_id_node_book_bindings"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_node_book_bindings_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_node_book_bindings")),
    )
    op.create_index(
        "ix_node_book_bindings_edition", "node_book_bindings", ["edition_id"], unique=False
    )
    op.create_index(
        op.f("ix_node_book_bindings_workspace_id"),
        "node_book_bindings",
        ["workspace_id"],
        unique=False,
    )
    op.create_index(
        "uq_node_book_binding_current",
        "node_book_bindings",
        ["node_id"],
        unique=True,
        postgresql_where=sa.text("is_current"),
    )
    op.create_table(
        "node_field_values",
        sa.Column("node_id", sa.UUID(), nullable=False),
        sa.Column("field_key", sa.String(length=80), nullable=False),
        sa.Column("value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("source_kind", sa.String(length=32), nullable=False),
        sa.Column("confidence", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("review_state", sa.String(length=20), nullable=False),
        sa.Column("evidence_observation_id", sa.UUID(), nullable=True),
        sa.Column("stage_run_id", sa.UUID(), nullable=True),
        sa.Column("supersedes_id", sa.UUID(), nullable=True),
        sa.Column("is_current", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "review_state IN ('proposed', 'accepted', 'edited', 'rejected', 'superseded')",
            name=op.f("ck_node_field_values_node_field_review_state"),
        ),
        sa.ForeignKeyConstraint(
            ["evidence_observation_id"],
            ["observations.id"],
            name=op.f("fk_node_field_values_evidence_observation_id_observations"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["node_id"],
            ["nodes.id"],
            name=op.f("fk_node_field_values_node_id_nodes"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["stage_run_id"],
            ["stage_runs.id"],
            name=op.f("fk_node_field_values_stage_run_id_stage_runs"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["supersedes_id"],
            ["node_field_values.id"],
            name=op.f("fk_node_field_values_supersedes_id_node_field_values"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_node_field_values_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_node_field_values")),
    )
    op.create_index(
        op.f("ix_node_field_values_workspace_id"),
        "node_field_values",
        ["workspace_id"],
        unique=False,
    )
    op.create_index(
        "uq_node_field_current",
        "node_field_values",
        ["node_id", "field_key"],
        unique=True,
        postgresql_where=sa.text("is_current"),
    )
    op.create_table(
        "node_taxon_values",
        sa.Column("node_id", sa.UUID(), nullable=False),
        sa.Column("taxon_id", sa.UUID(), nullable=False),
        sa.Column("source_kind", sa.String(length=32), nullable=False),
        sa.Column("confidence", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("review_state", sa.String(length=20), server_default="proposed", nullable=False),
        sa.Column("evidence_observation_id", sa.UUID(), nullable=True),
        sa.Column("stage_run_id", sa.UUID(), nullable=True),
        sa.Column("supersedes_id", sa.UUID(), nullable=True),
        sa.Column("is_current", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "review_state IN ('proposed', 'accepted', 'edited', 'rejected', 'superseded')",
            name=op.f("ck_node_taxon_values_node_taxon_review_state"),
        ),
        sa.CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name=op.f("ck_node_taxon_values_node_taxon_confidence"),
        ),
        sa.ForeignKeyConstraint(
            ["evidence_observation_id"],
            ["observations.id"],
            name=op.f("fk_node_taxon_values_evidence_observation_id_observations"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["node_id"],
            ["nodes.id"],
            name=op.f("fk_node_taxon_values_node_id_nodes"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["stage_run_id"],
            ["stage_runs.id"],
            name=op.f("fk_node_taxon_values_stage_run_id_stage_runs"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["supersedes_id"],
            ["node_taxon_values.id"],
            name=op.f("fk_node_taxon_values_supersedes_id_node_taxon_values"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["taxon_id"],
            ["taxons.id"],
            name=op.f("fk_node_taxon_values_taxon_id_taxons"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_node_taxon_values_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_node_taxon_values")),
    )
    op.create_index(
        op.f("ix_node_taxon_values_workspace_id"),
        "node_taxon_values",
        ["workspace_id"],
        unique=False,
    )
    op.create_index(
        "uq_node_taxon_current",
        "node_taxon_values",
        ["node_id", "taxon_id"],
        unique=True,
        postgresql_where=sa.text("is_current"),
    )
    op.create_table(
        "tool_runs",
        sa.Column("stage_run_id", sa.UUID(), nullable=True),
        sa.Column("tool_definition_revision_id", sa.UUID(), nullable=False),
        sa.Column("tool_connection_id", sa.UUID(), nullable=True),
        sa.Column("policy_revision_id", sa.UUID(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=200), nullable=False),
        sa.Column("state", sa.String(length=20), server_default="pending", nullable=False),
        sa.Column(
            "arguments_redacted",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("arguments_hash", sa.LargeBinary(), nullable=False),
        sa.Column("cache_status", sa.String(length=24), server_default="miss", nullable=False),
        sa.Column(
            "usage", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failure_code", sa.String(length=120), nullable=True),
        sa.Column("failure_detail", sa.Text(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "state IN ('pending', 'running', 'succeeded', 'failed', 'denied', 'cancelled')",
            name=op.f("ck_tool_runs_tool_run_state"),
        ),
        sa.ForeignKeyConstraint(
            ["policy_revision_id"],
            ["tool_policy_revisions.id"],
            name=op.f("fk_tool_runs_policy_revision_id_tool_policy_revisions"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["stage_run_id"],
            ["stage_runs.id"],
            name=op.f("fk_tool_runs_stage_run_id_stage_runs"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tool_connection_id"],
            ["tool_connections.id"],
            name=op.f("fk_tool_runs_tool_connection_id_tool_connections"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tool_definition_revision_id"],
            ["tool_definition_revisions.id"],
            name=op.f("fk_tool_runs_tool_definition_revision_id_tool_definition_revisions"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_tool_runs_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tool_runs")),
        sa.UniqueConstraint(
            "workspace_id",
            "idempotency_key",
            name=op.f("uq_tool_runs_workspace_id_idempotency_key"),
        ),
    )
    op.create_index("ix_tool_runs_stage", "tool_runs", ["stage_run_id", "started_at"], unique=False)
    op.create_index(op.f("ix_tool_runs_workspace_id"), "tool_runs", ["workspace_id"], unique=False)
    op.create_table(
        "external_evidence_artifacts",
        sa.Column("tool_run_id", sa.UUID(), nullable=False),
        sa.Column("source_adapter", sa.String(length=120), nullable=False),
        sa.Column("source_record_id", sa.String(length=1000), nullable=True),
        sa.Column("source_url", sa.Text(), nullable=True),
        sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("content_checksum", sa.String(length=64), nullable=False),
        sa.Column("normalized_result", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("evidence_excerpt", sa.Text(), nullable=True),
        sa.Column("attribution", sa.Text(), nullable=True),
        sa.Column("retention_class", sa.String(length=24), server_default="short", nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "retention_class IN ('cache', 'short', 'catalogue', 'preserved')",
            name=op.f("ck_external_evidence_artifacts_external_evidence_retention"),
        ),
        sa.ForeignKeyConstraint(
            ["tool_run_id"],
            ["tool_runs.id"],
            name=op.f("fk_external_evidence_artifacts_tool_run_id_tool_runs"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_external_evidence_artifacts_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_external_evidence_artifacts")),
        sa.UniqueConstraint(
            "workspace_id",
            "content_checksum",
            name=op.f("uq_external_evidence_artifacts_workspace_id_content_checksum"),
        ),
    )
    op.create_index(
        op.f("ix_external_evidence_artifacts_workspace_id"),
        "external_evidence_artifacts",
        ["workspace_id"],
        unique=False,
    )
    op.create_index(
        "ix_external_evidence_source",
        "external_evidence_artifacts",
        ["source_adapter", "source_record_id"],
        unique=False,
    )
    op.create_table(
        "book_identifiers",
        sa.Column("work_id", sa.UUID(), nullable=True),
        sa.Column("edition_id", sa.UUID(), nullable=True),
        sa.Column("identifier_type", sa.String(length=80), nullable=False),
        sa.Column("normalized_value", sa.String(length=500), nullable=False),
        sa.Column("observed_value", sa.String(length=500), nullable=True),
        sa.Column("checksum_valid", sa.Boolean(), nullable=True),
        sa.Column("source_kind", sa.String(length=32), nullable=False),
        sa.Column("confidence", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("review_state", sa.String(length=20), nullable=False),
        sa.Column("conflict_state", sa.String(length=24), server_default="clear", nullable=False),
        sa.Column("evidence_artifact_id", sa.UUID(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "review_state IN ('proposed', 'accepted', 'edited', 'rejected', 'superseded')",
            name=op.f("ck_book_identifiers_book_identifier_review_state"),
        ),
        sa.CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name=op.f("ck_book_identifiers_book_identifier_confidence"),
        ),
        sa.CheckConstraint(
            "num_nonnulls(work_id, edition_id) = 1",
            name=op.f("ck_book_identifiers_book_identifier_one_subject"),
        ),
        sa.ForeignKeyConstraint(
            ["edition_id"],
            ["book_editions.id"],
            name=op.f("fk_book_identifiers_edition_id_book_editions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["evidence_artifact_id"],
            ["external_evidence_artifacts.id"],
            name=op.f("fk_book_identifiers_evidence_artifact_id_external_evidence_artifacts"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["work_id"],
            ["book_works.id"],
            name=op.f("fk_book_identifiers_work_id_book_works"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_book_identifiers_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_book_identifiers")),
    )
    op.create_index(
        "ix_book_identifiers_lookup",
        "book_identifiers",
        ["workspace_id", "identifier_type", "normalized_value"],
        unique=False,
    )
    op.create_index(
        op.f("ix_book_identifiers_workspace_id"), "book_identifiers", ["workspace_id"], unique=False
    )
    op.create_table(
        "external_metadata_assertions",
        sa.Column("subject_type", sa.String(length=80), nullable=False),
        sa.Column("subject_id", sa.UUID(), nullable=False),
        sa.Column("field_path", sa.String(length=500), nullable=False),
        sa.Column("value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("normalized_value", sa.Text(), nullable=True),
        sa.Column("source_adapter", sa.String(length=120), nullable=False),
        sa.Column("source_record_id", sa.String(length=1000), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=True),
        sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("adapter_revision", sa.String(length=80), nullable=False),
        sa.Column("raw_artifact_checksum", sa.String(length=64), nullable=False),
        sa.Column("license_notes", sa.Text(), nullable=True),
        sa.Column("attribution", sa.Text(), nullable=True),
        sa.Column("confidence", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("review_state", sa.String(length=20), nullable=False),
        sa.Column("evidence_artifact_id", sa.UUID(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "review_state IN ('proposed', 'accepted', 'edited', 'rejected', 'superseded')",
            name=op.f("ck_external_metadata_assertions_external_assertion_review_state"),
        ),
        sa.CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name=op.f("ck_external_metadata_assertions_external_assertion_confidence"),
        ),
        sa.ForeignKeyConstraint(
            ["evidence_artifact_id"],
            ["external_evidence_artifacts.id"],
            name=op.f(
                "fk_external_metadata_assertions_evidence_artifact_id_external_evidence_artifacts"
            ),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_external_metadata_assertions_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_external_metadata_assertions")),
    )
    op.create_index(
        "ix_external_assertions_source",
        "external_metadata_assertions",
        ["source_adapter", "source_record_id"],
        unique=False,
    )
    op.create_index(
        "ix_external_assertions_subject",
        "external_metadata_assertions",
        ["subject_type", "subject_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_external_metadata_assertions_workspace_id"),
        "external_metadata_assertions",
        ["workspace_id"],
        unique=False,
    )
    # ### end Alembic commands ###
    _install_integrity_triggers()


def downgrade() -> None:
    _drop_integrity_functions()
    # ### commands auto generated by Alembic - please adjust! ###
    op.drop_index(
        op.f("ix_external_metadata_assertions_workspace_id"),
        table_name="external_metadata_assertions",
    )
    op.drop_index("ix_external_assertions_subject", table_name="external_metadata_assertions")
    op.drop_index("ix_external_assertions_source", table_name="external_metadata_assertions")
    op.drop_table("external_metadata_assertions")
    op.drop_index(op.f("ix_book_identifiers_workspace_id"), table_name="book_identifiers")
    op.drop_index("ix_book_identifiers_lookup", table_name="book_identifiers")
    op.drop_table("book_identifiers")
    op.drop_index("ix_external_evidence_source", table_name="external_evidence_artifacts")
    op.drop_index(
        op.f("ix_external_evidence_artifacts_workspace_id"),
        table_name="external_evidence_artifacts",
    )
    op.drop_table("external_evidence_artifacts")
    op.drop_index(op.f("ix_tool_runs_workspace_id"), table_name="tool_runs")
    op.drop_index("ix_tool_runs_stage", table_name="tool_runs")
    op.drop_table("tool_runs")
    op.drop_index(
        "uq_node_taxon_current",
        table_name="node_taxon_values",
        postgresql_where=sa.text("is_current"),
    )
    op.drop_index(op.f("ix_node_taxon_values_workspace_id"), table_name="node_taxon_values")
    op.drop_table("node_taxon_values")
    op.drop_index(
        "uq_node_field_current",
        table_name="node_field_values",
        postgresql_where=sa.text("is_current"),
    )
    op.drop_index(op.f("ix_node_field_values_workspace_id"), table_name="node_field_values")
    op.drop_table("node_field_values")
    op.drop_index(
        "uq_node_book_binding_current",
        table_name="node_book_bindings",
        postgresql_where=sa.text("is_current"),
    )
    op.drop_index(op.f("ix_node_book_bindings_workspace_id"), table_name="node_book_bindings")
    op.drop_index("ix_node_book_bindings_edition", table_name="node_book_bindings")
    op.drop_table("node_book_bindings")
    op.drop_index(
        "uq_node_attribute_current",
        table_name="node_attribute_values",
        postgresql_where=sa.text("is_current"),
    )
    op.drop_index(op.f("ix_node_attribute_values_workspace_id"), table_name="node_attribute_values")
    op.drop_index("ix_node_attribute_number", table_name="node_attribute_values")
    op.drop_index("ix_node_attribute_normalized_text", table_name="node_attribute_values")
    op.drop_table("node_attribute_values")
    op.drop_index(op.f("ix_artifacts_workspace_id"), table_name="artifacts")
    op.drop_table("artifacts")
    op.drop_index(op.f("ix_stage_runs_workspace_id"), table_name="stage_runs")
    op.drop_index("ix_stage_runs_runnable", table_name="stage_runs")
    op.drop_table("stage_runs")
    op.drop_index(op.f("ix_upload_sessions_workspace_id"), table_name="upload_sessions")
    op.drop_index("ix_upload_sessions_expiry", table_name="upload_sessions")
    op.drop_table("upload_sessions")
    op.drop_index(op.f("ix_stage_tasks_workspace_id"), table_name="stage_tasks")
    op.drop_table("stage_tasks")
    op.drop_index("ix_processing_runs_workspace_state", table_name="processing_runs")
    op.drop_index(op.f("ix_processing_runs_workspace_id"), table_name="processing_runs")
    op.drop_table("processing_runs")
    op.drop_index(
        op.f("ix_processing_stage_revisions_workspace_id"), table_name="processing_stage_revisions"
    )
    op.drop_table("processing_stage_revisions")
    op.drop_index(op.f("ix_observation_media_workspace_id"), table_name="observation_media")
    op.drop_table("observation_media")
    op.drop_index(op.f("ix_ingestion_entries_workspace_id"), table_name="ingestion_entries")
    op.drop_index("ix_ingestion_entries_batch_position", table_name="ingestion_entries")
    op.drop_table("ingestion_entries")
    op.drop_index(op.f("ix_embeddings_workspace_id"), table_name="embeddings")
    op.drop_index("ix_embeddings_node", table_name="embeddings")
    op.drop_index("ix_embeddings_media", table_name="embeddings")
    op.drop_table("embeddings")
    op.drop_index(op.f("ix_observations_workspace_id"), table_name="observations")
    op.drop_index("ix_observations_node_received", table_name="observations")
    op.drop_table("observations")
    op.drop_index(op.f("ix_node_tags_workspace_id"), table_name="node_tags")
    op.drop_table("node_tags")
    op.drop_index(op.f("ix_model_role_revisions_workspace_id"), table_name="model_role_revisions")
    op.drop_table("model_role_revisions")
    op.drop_index(
        "uq_labels_active_node", table_name="labels", postgresql_where=sa.text("status = 'active'")
    )
    op.drop_index(op.f("ix_labels_workspace_id"), table_name="labels")
    op.drop_index(op.f("ix_labels_node_id"), table_name="labels")
    op.drop_table("labels")
    op.drop_index("ix_ingestion_batches_workspace_status", table_name="ingestion_batches")
    op.drop_index(op.f("ix_ingestion_batches_workspace_id"), table_name="ingestion_batches")
    op.drop_table("ingestion_batches")
    op.drop_index(
        op.f("ix_embedding_model_revisions_workspace_id"), table_name="embedding_model_revisions"
    )
    op.drop_table("embedding_model_revisions")
    op.drop_index(op.f("ix_containment_events_workspace_id"), table_name="containment_events")
    op.drop_index("ix_containment_events_node_occurred", table_name="containment_events")
    op.drop_table("containment_events")
    op.drop_index(op.f("ix_catalogue_documents_workspace_id"), table_name="catalogue_documents")
    op.drop_index(
        "ix_catalogue_documents_title_trgm",
        table_name="catalogue_documents",
        postgresql_using="gin",
        postgresql_ops={"title": "gin_trgm_ops"},
    )
    op.drop_index(
        "ix_catalogue_documents_search_vector",
        table_name="catalogue_documents",
        postgresql_using="gin",
    )
    op.drop_index("ix_catalogue_documents_parent", table_name="catalogue_documents")
    op.drop_table("catalogue_documents")
    op.drop_index(
        op.f("ix_capability_declarations_workspace_id"), table_name="capability_declarations"
    )
    op.drop_table("capability_declarations")
    op.drop_index(
        op.f("ix_book_edition_contributors_workspace_id"), table_name="book_edition_contributors"
    )
    op.drop_table("book_edition_contributors")
    op.drop_index(op.f("ix_tool_policy_grants_workspace_id"), table_name="tool_policy_grants")
    op.drop_table("tool_policy_grants")
    op.drop_index(op.f("ix_taxon_attributes_workspace_id"), table_name="taxon_attributes")
    op.drop_table("taxon_attributes")
    op.drop_index(
        op.f("ix_processing_profile_revisions_workspace_id"),
        table_name="processing_profile_revisions",
    )
    op.drop_table("processing_profile_revisions")
    op.drop_index("ix_nodes_workspace_state", table_name="nodes")
    op.drop_index("ix_nodes_workspace_parent", table_name="nodes")
    op.drop_index("ix_nodes_workspace_kind", table_name="nodes")
    op.drop_index(op.f("ix_nodes_workspace_id"), table_name="nodes")
    op.drop_table("nodes")
    op.drop_index(op.f("ix_model_endpoints_workspace_id"), table_name="model_endpoints")
    op.drop_table("model_endpoints")
    op.drop_index("ix_book_editions_workspace_title", table_name="book_editions")
    op.drop_index(op.f("ix_book_editions_workspace_id"), table_name="book_editions")
    op.drop_index(op.f("ix_book_editions_work_id"), table_name="book_editions")
    op.drop_table("book_editions")
    op.drop_index(op.f("ix_auth_sessions_workspace_id"), table_name="auth_sessions")
    op.drop_index("ix_auth_sessions_account_expires", table_name="auth_sessions")
    op.drop_table("auth_sessions")
    op.drop_index("ix_audit_events_workspace_occurred", table_name="audit_events")
    op.drop_index(op.f("ix_audit_events_workspace_id"), table_name="audit_events")
    op.drop_index("ix_audit_events_subject", table_name="audit_events")
    op.drop_table("audit_events")
    op.drop_index(op.f("ix_workspace_members_workspace_id"), table_name="workspace_members")
    op.drop_index("ix_workspace_members_account_id", table_name="workspace_members")
    op.drop_table("workspace_members")
    op.drop_index(op.f("ix_tool_policy_revisions_workspace_id"), table_name="tool_policy_revisions")
    op.drop_table("tool_policy_revisions")
    op.drop_index(op.f("ix_tool_connections_workspace_id"), table_name="tool_connections")
    op.drop_table("tool_connections")
    op.drop_index(op.f("ix_taxons_workspace_id"), table_name="taxons")
    op.drop_index(op.f("ix_taxons_parent_id"), table_name="taxons")
    op.drop_table("taxons")
    op.drop_index(
        op.f("ix_task_contract_revisions_workspace_id"), table_name="task_contract_revisions"
    )
    op.drop_table("task_contract_revisions")
    op.drop_index(op.f("ix_tags_workspace_id"), table_name="tags")
    op.drop_table("tags")
    op.drop_index(op.f("ix_review_decisions_workspace_id"), table_name="review_decisions")
    op.drop_index("ix_review_decisions_subject", table_name="review_decisions")
    op.drop_table("review_decisions")
    op.drop_index(op.f("ix_provider_connections_workspace_id"), table_name="provider_connections")
    op.drop_table("provider_connections")
    op.drop_index(op.f("ix_processing_profiles_workspace_id"), table_name="processing_profiles")
    op.drop_table("processing_profiles")
    op.drop_index("ix_outbox_events_dispatch", table_name="outbox_events")
    op.drop_table("outbox_events")
    op.drop_index(op.f("ix_node_kinds_workspace_id"), table_name="node_kinds")
    op.drop_table("node_kinds")
    op.drop_index(op.f("ix_model_roles_workspace_id"), table_name="model_roles")
    op.drop_table("model_roles")
    op.drop_index(op.f("ix_media_assets_workspace_id"), table_name="media_assets")
    op.drop_table("media_assets")
    op.drop_index(op.f("ix_idempotency_records_workspace_id"), table_name="idempotency_records")
    op.drop_index("ix_idempotency_records_expiry", table_name="idempotency_records")
    op.drop_table("idempotency_records")
    op.drop_index(op.f("ix_devices_workspace_id"), table_name="devices")
    op.drop_table("devices")
    op.drop_index("ix_change_events_workspace_sequence", table_name="change_events")
    op.drop_table("change_events")
    op.drop_index("ix_book_works_workspace_title", table_name="book_works")
    op.drop_index(op.f("ix_book_works_workspace_id"), table_name="book_works")
    op.drop_table("book_works")
    op.drop_index("ix_book_contributors_workspace_name", table_name="book_contributors")
    op.drop_index(op.f("ix_book_contributors_workspace_id"), table_name="book_contributors")
    op.drop_table("book_contributors")
    op.drop_index(op.f("ix_attribute_definitions_workspace_id"), table_name="attribute_definitions")
    op.drop_table("attribute_definitions")
    op.drop_table("workspaces")
    op.drop_table("tool_definition_revisions")
    op.drop_table("accounts")
    # ### end Alembic commands ###
