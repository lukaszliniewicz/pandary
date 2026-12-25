"""add permanent record erasure, its ledger and the guarded blanking it needs

Revision ID: b1e4d7a2c905
Revises: b7c4e1a9d302
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "b1e4d7a2c905"
down_revision: str | Sequence[str] | None = "b7c4e1a9d302"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _replace_append_only_guards() -> None:
    # change_events keeps its existing commit_seq/cursor_id exception. Under an
    # explicitly marked erasure transaction it may additionally blank
    # changed_fields to the empty object, and nothing else.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION pandary_guard_change_event() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'UPDATE'
               AND (OLD.commit_seq IS NULL OR NEW.commit_seq IS NOT DISTINCT FROM OLD.commit_seq)
               AND to_jsonb(NEW) - 'commit_seq' - 'cursor_id'
                   = to_jsonb(OLD) - 'commit_seq' - 'cursor_id' THEN
                RETURN NEW;
            END IF;
            IF TG_OP = 'UPDATE'
               AND current_setting('pandary.erasure', true) = 'on'
               AND NEW.changed_fields = '{}'::jsonb
               AND to_jsonb(NEW) - 'changed_fields' = to_jsonb(OLD) - 'changed_fields' THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION '% is append-only', TG_TABLE_NAME USING ERRCODE = '55000';
        END;
        $$
        """
    )
    # audit_events.detail and containment_events.reason are the one column each
    # that an erasure may empty; every other change and every DELETE stays refused.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION pandary_reject_mutation() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'UPDATE'
               AND current_setting('pandary.erasure', true) = 'on' THEN
                IF TG_TABLE_NAME = 'audit_events' THEN
                    IF NEW.detail = '{}'::jsonb
                       AND to_jsonb(NEW) - 'detail' = to_jsonb(OLD) - 'detail' THEN
                        RETURN NEW;
                    END IF;
                ELSIF TG_TABLE_NAME = 'containment_events' THEN
                    IF NEW.reason IS NULL
                       AND to_jsonb(NEW) - 'reason' = to_jsonb(OLD) - 'reason' THEN
                        RETURN NEW;
                    END IF;
                END IF;
            END IF;
            RAISE EXCEPTION '% is append-only', TG_TABLE_NAME USING ERRCODE = '55000';
        END;
        $$
        """
    )


def _restore_append_only_guards() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION pandary_guard_change_event() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'UPDATE'
               AND (OLD.commit_seq IS NULL OR NEW.commit_seq IS NOT DISTINCT FROM OLD.commit_seq)
               AND to_jsonb(NEW) - 'commit_seq' - 'cursor_id'
                   = to_jsonb(OLD) - 'commit_seq' - 'cursor_id' THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION '% is append-only', TG_TABLE_NAME USING ERRCODE = '55000';
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION pandary_reject_mutation() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION '% is append-only', TG_TABLE_NAME USING ERRCODE = '55000';
        END;
        $$
        """
    )


def upgrade() -> None:
    op.add_column(
        "workspaces",
        sa.Column(
            "trash_auto_empty",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.add_column(
        "nodes",
        sa.Column("purged_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "erasure_jobs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "actor_account_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("accounts.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("state", sa.String(16), nullable=False, server_default="queued"),
        sa.Column("digest", sa.String(64), nullable=True),
        sa.Column(
            "planned",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("done", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("blocked", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("run_retries", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failure_code", sa.String(120), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "state IN ('queued', 'running', 'completed', 'failed')",
            name="erasure_job_state",
        ),
        sa.CheckConstraint(
            "done >= 0 AND total >= 0 AND done <= total",
            name="erasure_job_progress",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_erasure_jobs_workspace_id", "erasure_jobs", ["workspace_id"])
    op.create_index("ix_erasure_jobs_workspace_state", "erasure_jobs", ["workspace_id", "state"])
    op.create_table(
        "erasures",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "actor_account_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("accounts.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "job_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("erasure_jobs.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "node_ids",
            postgresql.ARRAY(postgresql.UUID(as_uuid=True)),
            nullable=False,
            server_default=sa.text("'{}'::uuid[]"),
        ),
        sa.Column(
            "media_keys",
            postgresql.ARRAY(sa.String(1024)),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
        sa.Column(
            "kept_media_keys",
            postgresql.ARRAY(sa.String(1024)),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
        sa.Column("state", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("failure_code", sa.String(120), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "state IN ('pending', 'finished', 'failed')",
            name="erasure_state",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_erasures_workspace_id", "erasures", ["workspace_id"])
    op.create_index("ix_erasures_workspace_state", "erasures", ["workspace_id", "state"])
    op.create_index("ix_erasures_job", "erasures", ["job_id"])
    _replace_append_only_guards()


def downgrade() -> None:
    _restore_append_only_guards()
    op.drop_index("ix_erasures_job", table_name="erasures")
    op.drop_index("ix_erasures_workspace_state", table_name="erasures")
    op.drop_index("ix_erasures_workspace_id", table_name="erasures")
    op.drop_table("erasures")
    op.drop_index("ix_erasure_jobs_workspace_state", table_name="erasure_jobs")
    op.drop_index("ix_erasure_jobs_workspace_id", table_name="erasure_jobs")
    op.drop_table("erasure_jobs")
    op.drop_column("nodes", "purged_at")
    op.drop_column("workspaces", "trash_auto_empty")
