"""serve change events in commit order through fresh cursors

Revision ID: b7e4c2a9d815
Revises: f3c8a1d6e204
Create Date: 2026-12-21

`sequence` is assigned when a change event is inserted, not when its transaction
commits, so paging on it skipped events that committed after a later one had been
served. A deferred constraint trigger now stamps each event with `commit_seq` at
commit time, under one global advisory lock: a stamp only becomes visible after
every smaller stamp has, so paging on `commit_seq` cannot skip.

Cursors become a separate `cursor_id`. Existing rows receive fresh values, so every
cursor issued before this revision is rejected once with `invalid_sync_cursor` and
clients pull the feed again from the start, recovering anything the old order skipped.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "b7e4c2a9d815"
down_revision: str | Sequence[str] | None = "f3c8a1d6e204"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# "PANDCOMT": the global lock that orders change-event commit stamps.
COMMIT_STAMP_LOCK = 0x50414E44434F4D54


def upgrade() -> None:
    # The append-only guard rejects every update; the stamp and cursor regeneration
    # need exactly two narrow ones.
    op.execute("DROP TRIGGER trg_change_events_append_only ON change_events")
    op.execute(
        """
        CREATE FUNCTION pandary_guard_change_event() RETURNS trigger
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
        CREATE TRIGGER trg_change_events_guard
        BEFORE UPDATE OR DELETE ON change_events
        FOR EACH ROW EXECUTE FUNCTION pandary_guard_change_event()
        """
    )

    op.execute("CREATE SEQUENCE change_event_commit_seq AS bigint CACHE 1")
    op.execute("ALTER TABLE change_events ADD COLUMN commit_seq bigint")
    # History keeps its existing order; new stamps follow it.
    op.execute("UPDATE change_events SET commit_seq = sequence")
    op.execute(
        "SELECT setval('change_event_commit_seq', "
        "COALESCE((SELECT max(sequence) FROM change_events), 0) + 1, false)"
    )
    op.execute(
        "ALTER TABLE change_events ADD COLUMN cursor_id uuid NOT NULL DEFAULT gen_random_uuid()"
    )
    op.create_unique_constraint("uq_change_events_cursor_id", "change_events", ["cursor_id"])
    op.create_index(
        "ix_change_events_workspace_commit_seq",
        "change_events",
        ["workspace_id", "commit_seq"],
    )
    op.drop_index("ix_change_events_workspace_sequence", table_name="change_events")

    op.execute(
        f"""
        CREATE FUNCTION pandary_stamp_change_event_commit() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            -- Held until this transaction ends, after its commit is visible, so
            -- the next stamp cannot become visible before this one.
            PERFORM pg_advisory_xact_lock({COMMIT_STAMP_LOCK});
            UPDATE change_events
            SET commit_seq = nextval('change_event_commit_seq')
            WHERE sequence = NEW.sequence;
            RETURN NULL;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE CONSTRAINT TRIGGER trg_change_events_commit_stamp
        AFTER INSERT ON change_events
        DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION pandary_stamp_change_event_commit()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER trg_change_events_commit_stamp ON change_events")
    op.execute("DROP FUNCTION pandary_stamp_change_event_commit()")
    op.create_index(
        "ix_change_events_workspace_sequence",
        "change_events",
        ["workspace_id", "sequence"],
    )
    op.drop_index("ix_change_events_workspace_commit_seq", table_name="change_events")
    op.drop_constraint("uq_change_events_cursor_id", "change_events", type_="unique")
    op.execute("ALTER TABLE change_events DROP COLUMN cursor_id")
    op.execute("ALTER TABLE change_events DROP COLUMN commit_seq")
    op.execute("DROP SEQUENCE change_event_commit_seq")
    op.execute("DROP TRIGGER trg_change_events_guard ON change_events")
    op.execute("DROP FUNCTION pandary_guard_change_event()")
    op.execute(
        """
        CREATE TRIGGER trg_change_events_append_only
        BEFORE UPDATE OR DELETE ON change_events
        FOR EACH ROW EXECUTE FUNCTION pandary_reject_mutation()
        """
    )
