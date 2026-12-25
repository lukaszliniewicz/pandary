"""add shared printer configuration and durable print jobs

Revision ID: c2d4510c9f42
Revises: 8f5e2c7a4b91
Create Date: 2026-08-03
"""

import json
import uuid
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c2d4510c9f42"
down_revision: str | Sequence[str] | None = "8f5e2c7a4b91"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DEFAULT_TEMPLATE = {
    "schema_version": 1,
    "layout": "adaptive",
    "code": {
        "format": "qr",
        "payload": "label_token",
        "error_correction": "Q",
        "quiet_zone_modules": 4,
        "minimum_module_dots": 2,
        "preferred_module_dots": 3,
    },
    "fields": {
        "human_code": True,
        "name": True,
        "kind": True,
        "breadcrumb": False,
    },
    "margins_mm": 1.0,
    "orientation": "auto",
}


def _record_columns() -> list[sa.Column[Any]]:
    return [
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
    ]


def _workspace_foreign_key(table_name: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["workspace_id"],
        ["workspaces.id"],
        name=op.f(f"fk_{table_name}_workspace_id_workspaces"),
        ondelete="CASCADE",
    )


def _create_workspace_index(table_name: str) -> None:
    op.create_index(
        op.f(f"ix_{table_name}_workspace_id"),
        table_name,
        ["workspace_id"],
        unique=False,
    )


def upgrade() -> None:
    op.create_table(
        "printer_media_profiles",
        sa.Column("stable_key", sa.String(length=160), nullable=False),
        sa.Column("display_name", sa.String(length=160), nullable=False),
        sa.Column("media_type", sa.String(length=20), nullable=False),
        sa.Column("shape", sa.String(length=20), nullable=False, server_default="rectangle"),
        sa.Column("width_mm", sa.Numeric(precision=8, scale=3), nullable=False),
        sa.Column("height_mm", sa.Numeric(precision=8, scale=3), nullable=True),
        sa.Column("gap_mm", sa.Numeric(precision=8, scale=3), nullable=False, server_default="0"),
        sa.Column(
            "preferred_rotation", sa.String(length=20), nullable=False, server_default="auto"
        ),
        sa.Column("source_catalog_key", sa.String(length=240), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        *_record_columns(),
        sa.CheckConstraint(
            "media_type IN ('continuous', 'die_cut')",
            name=op.f("ck_printer_media_profiles_printer_media_type"),
        ),
        sa.CheckConstraint(
            "shape IN ('rectangle', 'round')",
            name=op.f("ck_printer_media_profiles_printer_media_shape"),
        ),
        sa.CheckConstraint(
            "width_mm > 0", name=op.f("ck_printer_media_profiles_printer_media_positive_width")
        ),
        sa.CheckConstraint(
            "height_mm IS NULL OR height_mm > 0",
            name=op.f("ck_printer_media_profiles_printer_media_positive_height"),
        ),
        sa.CheckConstraint(
            "gap_mm >= 0",
            name=op.f("ck_printer_media_profiles_printer_media_nonnegative_gap"),
        ),
        _workspace_foreign_key("printer_media_profiles"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_printer_media_profiles")),
        sa.UniqueConstraint(
            "workspace_id",
            "stable_key",
            name=op.f("uq_printer_media_profiles_workspace_id_stable_key"),
        ),
    )
    _create_workspace_index("printer_media_profiles")

    op.create_table(
        "print_agents",
        sa.Column("device_id", sa.UUID(), nullable=False),
        sa.Column("display_name", sa.String(length=160), nullable=False),
        sa.Column("catalog_revision", sa.String(length=160), nullable=False),
        sa.Column(
            "supported_driver_keys",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column(
            "capabilities",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="offline"),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        *_record_columns(),
        sa.CheckConstraint(
            "status IN ('online', 'offline', 'revoked')",
            name=op.f("ck_print_agents_print_agent_status"),
        ),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["devices.id"],
            name=op.f("fk_print_agents_device_id_devices"),
            ondelete="CASCADE",
        ),
        _workspace_foreign_key("print_agents"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_print_agents")),
        sa.UniqueConstraint("device_id", name=op.f("uq_print_agents_device_id")),
    )
    _create_workspace_index("print_agents")

    op.create_table(
        "label_template_revisions",
        sa.Column("stable_key", sa.String(length=160), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("display_name", sa.String(length=160), nullable=False),
        sa.Column("layout_family", sa.String(length=20), nullable=False),
        sa.Column(
            "specification",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("lifecycle_state", sa.String(length=16), nullable=False, server_default="draft"),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        *_record_columns(),
        sa.CheckConstraint(
            "revision > 0",
            name=op.f("ck_label_template_revisions_label_template_positive_revision"),
        ),
        sa.CheckConstraint(
            "layout_family IN ('adaptive', 'compact', 'standard', 'large')",
            name=op.f("ck_label_template_revisions_label_template_layout_family"),
        ),
        sa.CheckConstraint(
            "lifecycle_state IN ('draft', 'active', 'retired')",
            name=op.f("ck_label_template_revisions_label_template_lifecycle"),
        ),
        _workspace_foreign_key("label_template_revisions"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_label_template_revisions")),
        sa.UniqueConstraint(
            "workspace_id",
            "stable_key",
            "revision",
            name=op.f("uq_label_template_revisions_workspace_id_stable_key_revision"),
        ),
    )
    _create_workspace_index("label_template_revisions")

    op.create_table(
        "printer_profiles",
        sa.Column("display_name", sa.String(length=160), nullable=False),
        sa.Column("catalog_model_key", sa.String(length=240), nullable=False),
        sa.Column("catalog_revision", sa.String(length=160), nullable=False),
        sa.Column("media_profile_id", sa.UUID(), nullable=True),
        sa.Column("catalog_media_key", sa.String(length=240), nullable=True),
        sa.Column("assigned_agent_id", sa.UUID(), nullable=True),
        sa.Column(
            "default_template_key", sa.String(length=160), nullable=False, server_default="standard"
        ),
        sa.Column("default_template_revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column(
            "setting_overrides",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("lifecycle_state", sa.String(length=16), nullable=False, server_default="active"),
        sa.Column(
            "last_test_status", sa.String(length=16), nullable=False, server_default="untested"
        ),
        sa.Column("last_tested_at", sa.DateTime(timezone=True), nullable=True),
        *_record_columns(),
        sa.CheckConstraint(
            "version > 0", name=op.f("ck_printer_profiles_printer_profile_positive_version")
        ),
        sa.CheckConstraint(
            "lifecycle_state IN ('active', 'retired')",
            name=op.f("ck_printer_profiles_printer_profile_lifecycle"),
        ),
        sa.CheckConstraint(
            "last_test_status IN ('untested', 'passed', 'failed')",
            name=op.f("ck_printer_profiles_printer_profile_test_status"),
        ),
        sa.ForeignKeyConstraint(
            ["assigned_agent_id"],
            ["print_agents.id"],
            name=op.f("fk_printer_profiles_assigned_agent_id_print_agents"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["media_profile_id"],
            ["printer_media_profiles.id"],
            name=op.f("fk_printer_profiles_media_profile_id_printer_media_profiles"),
            ondelete="SET NULL",
        ),
        _workspace_foreign_key("printer_profiles"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_printer_profiles")),
    )
    _create_workspace_index("printer_profiles")

    op.create_table(
        "printing_policies",
        sa.Column("default_profile_id", sa.UUID(), nullable=True),
        sa.Column(
            "default_template_key", sa.String(length=160), nullable=False, server_default="standard"
        ),
        sa.Column("default_template_revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("on_label_create", sa.String(length=16), nullable=False, server_default="ask"),
        sa.Column("default_copies", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        *_record_columns(),
        sa.CheckConstraint(
            "version > 0", name=op.f("ck_printing_policies_printing_policy_positive_version")
        ),
        sa.CheckConstraint(
            "on_label_create IN ('ask', 'queue', 'never')",
            name=op.f("ck_printing_policies_printing_policy_create_mode"),
        ),
        sa.CheckConstraint(
            "default_copies BETWEEN 1 AND 100",
            name=op.f("ck_printing_policies_printing_policy_default_copies"),
        ),
        sa.ForeignKeyConstraint(
            ["default_profile_id"],
            ["printer_profiles.id"],
            name=op.f("fk_printing_policies_default_profile_id_printer_profiles"),
            ondelete="SET NULL",
        ),
        _workspace_foreign_key("printing_policies"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_printing_policies")),
        sa.UniqueConstraint("workspace_id", name=op.f("uq_printing_policies_workspace_id")),
    )
    _create_workspace_index("printing_policies")

    op.create_table(
        "print_jobs",
        sa.Column("label_id", sa.UUID(), nullable=True),
        sa.Column("printer_profile_id", sa.UUID(), nullable=True),
        sa.Column("target_agent_id", sa.UUID(), nullable=True),
        sa.Column("created_by_account_id", sa.UUID(), nullable=False),
        sa.Column("created_by_device_id", sa.UUID(), nullable=True),
        sa.Column("client_operation_id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("copies", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("state", sa.String(length=32), nullable=False, server_default="queued"),
        sa.Column(
            "document_snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "template_snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "media_snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "profile_snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("lease_token", sa.UUID(), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("printed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_code", sa.String(length=120), nullable=True),
        sa.Column("last_error_detail", sa.Text(), nullable=True),
        *_record_columns(),
        sa.CheckConstraint("kind IN ('label', 'test')", name=op.f("ck_print_jobs_print_job_kind")),
        sa.CheckConstraint("copies BETWEEN 1 AND 100", name=op.f("ck_print_jobs_print_job_copies")),
        sa.CheckConstraint(
            "attempt_count >= 0", name=op.f("ck_print_jobs_print_job_nonnegative_attempts")
        ),
        sa.CheckConstraint(
            "state IN ('queued', 'waiting_for_printer', 'claimed', 'preparing', "
            "'connecting', 'sending', 'awaiting_completion', 'printed', "
            "'needs_attention', 'outcome_unknown', 'cancelled')",
            name=op.f("ck_print_jobs_print_job_state"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by_account_id"],
            ["accounts.id"],
            name=op.f("fk_print_jobs_created_by_account_id_accounts"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_device_id"],
            ["devices.id"],
            name=op.f("fk_print_jobs_created_by_device_id_devices"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["label_id"],
            ["labels.id"],
            name=op.f("fk_print_jobs_label_id_labels"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["printer_profile_id"],
            ["printer_profiles.id"],
            name=op.f("fk_print_jobs_printer_profile_id_printer_profiles"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["target_agent_id"],
            ["print_agents.id"],
            name=op.f("fk_print_jobs_target_agent_id_print_agents"),
            ondelete="SET NULL",
        ),
        _workspace_foreign_key("print_jobs"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_print_jobs")),
        sa.UniqueConstraint(
            "workspace_id",
            "client_operation_id",
            name=op.f("uq_print_jobs_workspace_id_client_operation_id"),
        ),
    )
    _create_workspace_index("print_jobs")
    op.create_index(op.f("ix_print_jobs_label_id"), "print_jobs", ["label_id"], unique=False)
    op.create_index(
        op.f("ix_print_jobs_printer_profile_id"),
        "print_jobs",
        ["printer_profile_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_print_jobs_target_agent_id"),
        "print_jobs",
        ["target_agent_id"],
        unique=False,
    )
    op.create_index(
        "ix_print_jobs_queue",
        "print_jobs",
        ["workspace_id", "state", "created_at"],
        unique=False,
    )

    op.create_table(
        "print_attempts",
        sa.Column("job_id", sa.UUID(), nullable=False),
        sa.Column("agent_id", sa.UUID(), nullable=True),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(length=24), nullable=False),
        sa.Column("driver_key", sa.String(length=160), nullable=False),
        sa.Column("driver_version", sa.String(length=80), nullable=False),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("bytes_sent", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "completion_confidence", sa.String(length=24), nullable=False, server_default="none"
        ),
        sa.Column("error_code", sa.String(length=120), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column(
            "diagnostics",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        *_record_columns(),
        sa.CheckConstraint(
            "sequence > 0", name=op.f("ck_print_attempts_print_attempt_positive_sequence")
        ),
        sa.CheckConstraint(
            "bytes_sent >= 0", name=op.f("ck_print_attempts_print_attempt_nonnegative_bytes")
        ),
        sa.CheckConstraint(
            "state IN ('started', 'printed', 'failed', 'outcome_unknown')",
            name=op.f("ck_print_attempts_print_attempt_state"),
        ),
        sa.CheckConstraint(
            "completion_confidence IN ('none', 'transport_ack', 'printer_ack', 'assumed')",
            name=op.f("ck_print_attempts_print_attempt_completion_confidence"),
        ),
        sa.ForeignKeyConstraint(
            ["agent_id"],
            ["print_agents.id"],
            name=op.f("fk_print_attempts_agent_id_print_agents"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["print_jobs.id"],
            name=op.f("fk_print_attempts_job_id_print_jobs"),
            ondelete="CASCADE",
        ),
        _workspace_foreign_key("print_attempts"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_print_attempts")),
        sa.UniqueConstraint("job_id", "sequence", name=op.f("uq_print_attempts_job_id_sequence")),
    )
    _create_workspace_index("print_attempts")
    op.create_index(
        "ix_print_attempts_job_created",
        "print_attempts",
        ["job_id", "created_at"],
        unique=False,
    )

    connection = op.get_bind()
    workspace_ids = connection.execute(sa.text("SELECT id FROM workspaces")).scalars().all()
    for workspace_id in workspace_ids:
        connection.execute(
            sa.text(
                """
                INSERT INTO label_template_revisions (
                    id, workspace_id, stable_key, revision, display_name,
                    layout_family, specification, lifecycle_state, activated_at
                ) VALUES (
                    :id, :workspace_id, 'standard', 1, 'Standard identity label',
                    'adaptive', CAST(:specification AS jsonb), 'active', CURRENT_TIMESTAMP
                )
                """
            ),
            {
                "id": uuid.uuid5(workspace_id, "pandary:label-template:standard:v1"),
                "workspace_id": workspace_id,
                "specification": json.dumps(DEFAULT_TEMPLATE, separators=(",", ":")),
            },
        )
        connection.execute(
            sa.text(
                """
                INSERT INTO printing_policies (
                    id, workspace_id, default_template_key,
                    default_template_revision, on_label_create, default_copies, version
                ) VALUES (
                    :id, :workspace_id, 'standard', 1, 'ask', 1, 1
                )
                """
            ),
            {
                "id": uuid.uuid5(workspace_id, "pandary:printing-policy:v1"),
                "workspace_id": workspace_id,
            },
        )


def downgrade() -> None:
    op.drop_index("ix_print_attempts_job_created", table_name="print_attempts")
    op.drop_index(op.f("ix_print_attempts_workspace_id"), table_name="print_attempts")
    op.drop_table("print_attempts")
    op.drop_index("ix_print_jobs_queue", table_name="print_jobs")
    op.drop_index(op.f("ix_print_jobs_target_agent_id"), table_name="print_jobs")
    op.drop_index(op.f("ix_print_jobs_printer_profile_id"), table_name="print_jobs")
    op.drop_index(op.f("ix_print_jobs_label_id"), table_name="print_jobs")
    op.drop_index(op.f("ix_print_jobs_workspace_id"), table_name="print_jobs")
    op.drop_table("print_jobs")
    op.drop_index(op.f("ix_printing_policies_workspace_id"), table_name="printing_policies")
    op.drop_table("printing_policies")
    op.drop_index(op.f("ix_printer_profiles_workspace_id"), table_name="printer_profiles")
    op.drop_table("printer_profiles")
    op.drop_index(
        op.f("ix_label_template_revisions_workspace_id"),
        table_name="label_template_revisions",
    )
    op.drop_table("label_template_revisions")
    op.drop_index(op.f("ix_print_agents_workspace_id"), table_name="print_agents")
    op.drop_table("print_agents")
    op.drop_index(
        op.f("ix_printer_media_profiles_workspace_id"),
        table_name="printer_media_profiles",
    )
    op.drop_table("printer_media_profiles")
