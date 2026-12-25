package io.github.lukaszliniewicz.pandary.data.local

import android.content.Context
import androidx.room.Database
import androidx.room.Room
import androidx.room.RoomDatabase
import androidx.room.migration.Migration
import androidx.sqlite.db.SupportSQLiteDatabase

@Database(
    entities = [
        LocationEntity::class,
        CaptureEntity::class,
        CapturePhotoEntity::class,
        OutboxEntity::class,
        MediaUploadEntity::class,
        SyncedNodeEntity::class,
        AttributeDefinitionEntity::class,
        SyncChangeEntity::class,
        ProcessingRunEntity::class,
        NodeReclassificationEntity::class,
        SettingEntity::class,
        PrinterMediaEntity::class,
        LabelTemplateEntity::class,
        PrintAgentEntity::class,
        PrinterProfileEntity::class,
        PrinterBindingEntity::class,
        LabelEntity::class,
        PrintJobEntity::class,
        PrintAttemptEntity::class,
        CaptureRecoveryPlanEntity::class,
        CaptureRecoveryMediaEntity::class,
        CollectionEntity::class,
        NodeCollectionMembershipEntity::class,
        NodeCollectionIntentEntity::class,
        CategoryCacheEntity::class,
    ],
    version = 16,
    exportSchema = true,
)
abstract class PandaryDatabase : RoomDatabase() {
    abstract fun pandaryDao(): PandaryDao
    abstract fun printingDao(): PrintingDao

    companion object {
        @Volatile
        private var instance: PandaryDatabase? = null

        fun getInstance(context: Context): PandaryDatabase = instance ?: synchronized(this) {
            instance ?: Room.databaseBuilder(
                context.applicationContext,
                PandaryDatabase::class.java,
                "pandary.db",
            ).addMigrations(
                MIGRATION_1_2,
                MIGRATION_2_3,
                MIGRATION_3_4,
                MIGRATION_4_5,
                MIGRATION_5_6,
                MIGRATION_6_7,
                MIGRATION_7_8,
                MIGRATION_8_9,
                MIGRATION_9_10,
                MIGRATION_10_11,
                MIGRATION_11_12,
                MIGRATION_12_13,
                MIGRATION_13_14,
                MIGRATION_14_15,
                MIGRATION_15_16,
            ).build().also { instance = it }
        }

        internal val MIGRATION_1_2 = object : Migration(1, 2) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL("ALTER TABLE captures ADD COLUMN quantity INTEGER")
                db.execSQL(
                    """
                    CREATE TABLE IF NOT EXISTS capture_photos (
                        capture_id TEXT NOT NULL,
                        position INTEGER NOT NULL,
                        path TEXT NOT NULL,
                        PRIMARY KEY(capture_id, position),
                        FOREIGN KEY(capture_id) REFERENCES captures(id)
                            ON UPDATE NO ACTION ON DELETE CASCADE
                    )
                    """.trimIndent(),
                )
                db.execSQL(
                    "CREATE INDEX IF NOT EXISTS index_capture_photos_capture_id " +
                        "ON capture_photos(capture_id)",
                )
                db.execSQL(
                    "CREATE UNIQUE INDEX IF NOT EXISTS index_capture_photos_path " +
                        "ON capture_photos(path)",
                )
                db.execSQL(
                    """
                    INSERT OR IGNORE INTO capture_photos(capture_id, position, path)
                    SELECT id, 0, photo_path FROM captures
                    WHERE photo_path IS NOT NULL AND trim(photo_path) != ''
                    """.trimIndent(),
                )
            }
        }

        internal val MIGRATION_2_3 = object : Migration(2, 3) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL(
                    """
                    CREATE TABLE IF NOT EXISTS printer_media_profiles (
                        id TEXT NOT NULL PRIMARY KEY,
                        stable_key TEXT NOT NULL,
                        display_name TEXT NOT NULL,
                        media_type TEXT NOT NULL,
                        shape TEXT NOT NULL,
                        width_mm REAL NOT NULL,
                        height_mm REAL,
                        gap_mm REAL NOT NULL,
                        preferred_rotation TEXT NOT NULL,
                        source_catalog_key TEXT,
                        archived_at INTEGER,
                        sync_state TEXT NOT NULL,
                        updated_at INTEGER NOT NULL
                    )
                    """.trimIndent(),
                )
                db.execSQL(
                    "CREATE UNIQUE INDEX IF NOT EXISTS index_printer_media_profiles_stable_key " +
                        "ON printer_media_profiles(stable_key)",
                )
                db.execSQL(
                    """
                    CREATE TABLE IF NOT EXISTS label_template_revisions (
                        id TEXT NOT NULL PRIMARY KEY,
                        stable_key TEXT NOT NULL,
                        revision INTEGER NOT NULL,
                        display_name TEXT NOT NULL,
                        layout_family TEXT NOT NULL,
                        specification_json TEXT NOT NULL,
                        lifecycle_state TEXT NOT NULL,
                        sync_state TEXT NOT NULL,
                        created_at INTEGER NOT NULL
                    )
                    """.trimIndent(),
                )
                db.execSQL(
                    "CREATE UNIQUE INDEX IF NOT EXISTS " +
                        "index_label_template_revisions_stable_key_revision " +
                        "ON label_template_revisions(stable_key, revision)",
                )
                db.execSQL(
                    """
                    CREATE TABLE IF NOT EXISTS print_agents (
                        id TEXT NOT NULL PRIMARY KEY,
                        device_id TEXT NOT NULL,
                        display_name TEXT NOT NULL,
                        catalog_revision TEXT NOT NULL,
                        supported_driver_keys_json TEXT NOT NULL,
                        capabilities_json TEXT NOT NULL,
                        status TEXT NOT NULL,
                        last_seen_at INTEGER,
                        sync_state TEXT NOT NULL
                    )
                    """.trimIndent(),
                )
                db.execSQL(
                    "CREATE UNIQUE INDEX IF NOT EXISTS index_print_agents_device_id " +
                        "ON print_agents(device_id)",
                )
                db.execSQL(
                    """
                    CREATE TABLE IF NOT EXISTS printer_profiles (
                        id TEXT NOT NULL PRIMARY KEY,
                        display_name TEXT NOT NULL,
                        catalog_model_key TEXT NOT NULL,
                        catalog_revision TEXT NOT NULL,
                        media_profile_id TEXT,
                        catalog_media_key TEXT,
                        assigned_agent_id TEXT,
                        default_template_key TEXT NOT NULL,
                        default_template_revision INTEGER NOT NULL,
                        setting_overrides_json TEXT NOT NULL,
                        version INTEGER NOT NULL,
                        lifecycle_state TEXT NOT NULL,
                        last_test_status TEXT NOT NULL,
                        last_tested_at INTEGER,
                        simulation_only INTEGER NOT NULL,
                        sync_state TEXT NOT NULL,
                        created_at INTEGER NOT NULL,
                        updated_at INTEGER NOT NULL,
                        FOREIGN KEY(media_profile_id) REFERENCES printer_media_profiles(id)
                            ON UPDATE NO ACTION ON DELETE SET NULL,
                        FOREIGN KEY(assigned_agent_id) REFERENCES print_agents(id)
                            ON UPDATE NO ACTION ON DELETE SET NULL
                    )
                    """.trimIndent(),
                )
                db.execSQL(
                    "CREATE INDEX IF NOT EXISTS index_printer_profiles_media_profile_id " +
                        "ON printer_profiles(media_profile_id)",
                )
                db.execSQL(
                    "CREATE INDEX IF NOT EXISTS index_printer_profiles_assigned_agent_id " +
                        "ON printer_profiles(assigned_agent_id)",
                )
                db.execSQL(
                    """
                    CREATE TABLE IF NOT EXISTS labels (
                        id TEXT NOT NULL PRIMARY KEY,
                        node_id TEXT,
                        token TEXT NOT NULL,
                        human_code TEXT NOT NULL,
                        payload TEXT NOT NULL,
                        payload_version INTEGER NOT NULL,
                        template_revision TEXT NOT NULL,
                        status TEXT NOT NULL,
                        sync_state TEXT NOT NULL,
                        created_at INTEGER NOT NULL,
                        revoked_at INTEGER,
                        FOREIGN KEY(node_id) REFERENCES locations(id)
                            ON UPDATE NO ACTION ON DELETE SET NULL
                    )
                    """.trimIndent(),
                )
                db.execSQL(
                    "CREATE UNIQUE INDEX IF NOT EXISTS index_labels_token ON labels(token)",
                )
                db.execSQL(
                    "CREATE UNIQUE INDEX IF NOT EXISTS index_labels_human_code " +
                        "ON labels(human_code)",
                )
                db.execSQL(
                    "CREATE INDEX IF NOT EXISTS index_labels_node_id_status " +
                        "ON labels(node_id, status)",
                )
                db.execSQL(
                    """
                    CREATE TABLE IF NOT EXISTS print_jobs (
                        id TEXT NOT NULL PRIMARY KEY,
                        server_id TEXT,
                        label_id TEXT,
                        printer_profile_id TEXT,
                        client_operation_id TEXT NOT NULL,
                        kind TEXT NOT NULL,
                        copies INTEGER NOT NULL,
                        state TEXT NOT NULL,
                        document_snapshot_json TEXT NOT NULL,
                        template_snapshot_json TEXT NOT NULL,
                        media_snapshot_json TEXT NOT NULL,
                        profile_snapshot_json TEXT NOT NULL,
                        content_sha256 TEXT NOT NULL,
                        attempt_count INTEGER NOT NULL,
                        lease_token TEXT,
                        lease_expires_at INTEGER,
                        printed_at INTEGER,
                        last_error_code TEXT,
                        last_error_detail TEXT,
                        sync_state TEXT NOT NULL,
                        created_at INTEGER NOT NULL,
                        updated_at INTEGER NOT NULL,
                        FOREIGN KEY(label_id) REFERENCES labels(id)
                            ON UPDATE NO ACTION ON DELETE SET NULL,
                        FOREIGN KEY(printer_profile_id) REFERENCES printer_profiles(id)
                            ON UPDATE NO ACTION ON DELETE SET NULL
                    )
                    """.trimIndent(),
                )
                db.execSQL(
                    "CREATE INDEX IF NOT EXISTS index_print_jobs_label_id ON print_jobs(label_id)",
                )
                db.execSQL(
                    "CREATE INDEX IF NOT EXISTS index_print_jobs_printer_profile_id " +
                        "ON print_jobs(printer_profile_id)",
                )
                db.execSQL(
                    "CREATE INDEX IF NOT EXISTS index_print_jobs_state_created_at " +
                        "ON print_jobs(state, created_at)",
                )
                db.execSQL(
                    "CREATE UNIQUE INDEX IF NOT EXISTS index_print_jobs_client_operation_id " +
                        "ON print_jobs(client_operation_id)",
                )
                db.execSQL(
                    """
                    CREATE TABLE IF NOT EXISTS print_attempts (
                        id TEXT NOT NULL PRIMARY KEY,
                        job_id TEXT NOT NULL,
                        sequence INTEGER NOT NULL,
                        state TEXT NOT NULL,
                        driver_key TEXT NOT NULL,
                        driver_version TEXT NOT NULL,
                        started_at INTEGER NOT NULL,
                        finished_at INTEGER,
                        bytes_sent INTEGER NOT NULL,
                        completion_confidence TEXT NOT NULL,
                        error_code TEXT,
                        error_detail TEXT,
                        diagnostics_json TEXT NOT NULL,
                        FOREIGN KEY(job_id) REFERENCES print_jobs(id)
                            ON UPDATE NO ACTION ON DELETE CASCADE
                    )
                    """.trimIndent(),
                )
                db.execSQL(
                    "CREATE UNIQUE INDEX IF NOT EXISTS index_print_attempts_job_id_sequence " +
                        "ON print_attempts(job_id, sequence)",
                )
                db.execSQL(
                    "CREATE INDEX IF NOT EXISTS index_print_attempts_job_id " +
                        "ON print_attempts(job_id)",
                )
            }
        }

        internal val MIGRATION_3_4 = object : Migration(3, 4) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL(
                    """
                    CREATE TABLE IF NOT EXISTS printer_bindings (
                        id TEXT NOT NULL PRIMARY KEY,
                        profile_id TEXT,
                        transport TEXT NOT NULL,
                        device_address TEXT NOT NULL,
                        display_name TEXT,
                        association_id INTEGER,
                        bond_state INTEGER NOT NULL,
                        lifecycle_state TEXT NOT NULL,
                        inspection_status TEXT NOT NULL,
                        diagnostic_json TEXT,
                        candidate_model_keys_json TEXT NOT NULL,
                        last_error TEXT,
                        last_seen_at INTEGER,
                        created_at INTEGER NOT NULL,
                        updated_at INTEGER NOT NULL,
                        FOREIGN KEY(profile_id) REFERENCES printer_profiles(id)
                            ON UPDATE NO ACTION ON DELETE SET NULL
                    )
                    """.trimIndent(),
                )
                db.execSQL(
                    "CREATE UNIQUE INDEX IF NOT EXISTS index_printer_bindings_device_address " +
                        "ON printer_bindings(device_address)",
                )
                db.execSQL(
                    "CREATE UNIQUE INDEX IF NOT EXISTS index_printer_bindings_profile_id " +
                        "ON printer_bindings(profile_id)",
                )
            }
        }

        internal val MIGRATION_4_5 = object : Migration(4, 5) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL("ALTER TABLE locations ADD COLUMN workspace_id TEXT")
                db.execSQL("ALTER TABLE locations ADD COLUMN updated_at INTEGER NOT NULL DEFAULT 0")
                db.execSQL("UPDATE locations SET updated_at = created_at")
                db.execSQL("ALTER TABLE locations ADD COLUMN server_version INTEGER")
                db.execSQL("ALTER TABLE locations ADD COLUMN archived_at INTEGER")
                db.execSQL(
                    "ALTER TABLE locations ADD COLUMN sync_state TEXT NOT NULL DEFAULT 'Pending'",
                )
                db.execSQL("DROP INDEX IF EXISTS index_locations_parent_scope_normalized_name")
                db.execSQL(
                    "CREATE UNIQUE INDEX IF NOT EXISTS " +
                        "index_locations_workspace_id_parent_scope_normalized_name " +
                        "ON locations(workspace_id, parent_scope, normalized_name)",
                )
                db.execSQL(
                    "CREATE INDEX IF NOT EXISTS index_locations_workspace_id " +
                        "ON locations(workspace_id)",
                )

                db.execSQL("ALTER TABLE captures ADD COLUMN workspace_id TEXT")
                db.execSQL("ALTER TABLE captures ADD COLUMN ingestion_batch_id TEXT")
                db.execSQL("ALTER TABLE captures ADD COLUMN ingestion_entry_id TEXT")
                db.execSQL("ALTER TABLE captures ADD COLUMN client_entry_id TEXT")
                db.execSQL("ALTER TABLE captures ADD COLUMN observation_id TEXT")
                db.execSQL("ALTER TABLE captures ADD COLUMN server_version INTEGER")
                db.execSQL("ALTER TABLE captures ADD COLUMN archived_at INTEGER")
                db.execSQL(
                    "CREATE INDEX IF NOT EXISTS index_captures_workspace_id ON captures(workspace_id)",
                )

                db.execSQL("ALTER TABLE outbox ADD COLUMN workspace_id TEXT")
                db.execSQL(
                    "ALTER TABLE outbox ADD COLUMN aggregate_type TEXT NOT NULL DEFAULT 'unknown'",
                )
                db.execSQL(
                    "ALTER TABLE outbox ADD COLUMN schema_version INTEGER NOT NULL DEFAULT 1",
                )
                db.execSQL(
                    "ALTER TABLE outbox ADD COLUMN payload_json TEXT NOT NULL DEFAULT '{}'",
                )
                db.execSQL("ALTER TABLE outbox ADD COLUMN dependency_id TEXT")
                db.execSQL(
                    "ALTER TABLE outbox ADD COLUMN available_at INTEGER NOT NULL DEFAULT 0",
                )
                db.execSQL("UPDATE outbox SET available_at = created_at")
                db.execSQL("ALTER TABLE outbox ADD COLUMN last_attempt_at INTEGER")
                db.execSQL("ALTER TABLE outbox ADD COLUMN error_code TEXT")
                db.execSQL("ALTER TABLE outbox ADD COLUMN acknowledged_at INTEGER")
                db.execSQL(
                    "CREATE INDEX IF NOT EXISTS index_outbox_workspace_id_state_available_at " +
                        "ON outbox(workspace_id, state, available_at)",
                )
                db.execSQL(
                    "CREATE INDEX IF NOT EXISTS index_outbox_dependency_id ON outbox(dependency_id)",
                )

                db.execSQL(
                    """
                    CREATE TABLE IF NOT EXISTS media_uploads (
                        id TEXT NOT NULL PRIMARY KEY,
                        workspace_id TEXT,
                        capture_id TEXT NOT NULL,
                        media_kind TEXT NOT NULL,
                        position INTEGER NOT NULL,
                        path TEXT NOT NULL,
                        mime_type TEXT NOT NULL,
                        sha256 TEXT,
                        byte_size INTEGER,
                        server_upload_id TEXT,
                        server_media_id TEXT,
                        state TEXT NOT NULL,
                        created_at INTEGER NOT NULL,
                        updated_at INTEGER NOT NULL,
                        FOREIGN KEY(capture_id) REFERENCES captures(id)
                            ON UPDATE NO ACTION ON DELETE CASCADE
                    )
                    """.trimIndent(),
                )
                db.execSQL(
                    "CREATE UNIQUE INDEX IF NOT EXISTS " +
                        "index_media_uploads_capture_id_media_kind_position " +
                        "ON media_uploads(capture_id, media_kind, position)",
                )
                db.execSQL(
                    "CREATE INDEX IF NOT EXISTS index_media_uploads_workspace_id_state " +
                        "ON media_uploads(workspace_id, state)",
                )
                db.execSQL(
                    "CREATE UNIQUE INDEX IF NOT EXISTS index_media_uploads_path " +
                        "ON media_uploads(path)",
                )

                db.execSQL(
                    """
                    CREATE TABLE IF NOT EXISTS synced_nodes (
                        id TEXT NOT NULL PRIMARY KEY,
                        workspace_id TEXT NOT NULL,
                        parent_id TEXT,
                        kind_key TEXT NOT NULL,
                        title TEXT,
                        record_state TEXT NOT NULL,
                        version INTEGER NOT NULL,
                        representative_media_id TEXT,
                        detail_json TEXT NOT NULL,
                        archived_at INTEGER,
                        deleted_at INTEGER,
                        updated_at INTEGER NOT NULL
                    )
                    """.trimIndent(),
                )
                db.execSQL(
                    "CREATE INDEX IF NOT EXISTS index_synced_nodes_workspace_id_parent_id " +
                        "ON synced_nodes(workspace_id, parent_id)",
                )
                db.execSQL(
                    "CREATE INDEX IF NOT EXISTS index_synced_nodes_workspace_id_record_state " +
                        "ON synced_nodes(workspace_id, record_state)",
                )

                db.execSQL(
                    """
                    CREATE TABLE IF NOT EXISTS sync_change_events (
                        id TEXT NOT NULL PRIMARY KEY,
                        workspace_id TEXT NOT NULL,
                        entity_type TEXT NOT NULL,
                        entity_id TEXT NOT NULL,
                        operation TEXT NOT NULL,
                        entity_version INTEGER,
                        changed_fields_json TEXT NOT NULL,
                        operation_id TEXT,
                        created_at INTEGER NOT NULL,
                        applied_at INTEGER NOT NULL
                    )
                    """.trimIndent(),
                )
                db.execSQL(
                    "CREATE INDEX IF NOT EXISTS index_sync_change_events_workspace_id_created_at " +
                        "ON sync_change_events(workspace_id, created_at)",
                )
                db.execSQL(
                    "CREATE INDEX IF NOT EXISTS index_sync_change_events_workspace_id_entity_id " +
                        "ON sync_change_events(workspace_id, entity_id)",
                )
            }
        }

        internal val MIGRATION_5_6 = object : Migration(5, 6) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL(
                    """
                    CREATE TABLE IF NOT EXISTS processing_runs (
                        id TEXT NOT NULL PRIMARY KEY,
                        workspace_id TEXT NOT NULL,
                        node_id TEXT NOT NULL,
                        observation_id TEXT NOT NULL,
                        profile_revision_id TEXT NOT NULL,
                        state TEXT NOT NULL,
                        failure_code TEXT,
                        failure_detail TEXT,
                        retry_idempotency_supported INTEGER NOT NULL,
                        source_operation_id TEXT,
                        requested_at INTEGER NOT NULL,
                        started_at INTEGER,
                        completed_at INTEGER,
                        updated_at INTEGER NOT NULL
                    )
                    """.trimIndent(),
                )
                db.execSQL(
                    "CREATE INDEX IF NOT EXISTS index_processing_runs_workspace_id_" +
                        "node_id_updated_at " +
                        "ON processing_runs(workspace_id, node_id, updated_at)",
                )
                db.execSQL(
                    "CREATE UNIQUE INDEX IF NOT EXISTS " +
                        "index_processing_runs_workspace_id_source_operation_id " +
                        "ON processing_runs(workspace_id, source_operation_id)",
                )
            }
        }

        internal val MIGRATION_6_7 = object : Migration(6, 7) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL(
                    """
                    CREATE TABLE IF NOT EXISTS node_reclassifications (
                        id TEXT NOT NULL PRIMARY KEY,
                        workspace_id TEXT NOT NULL,
                        node_id TEXT NOT NULL,
                        source_observation_id TEXT NOT NULL,
                        processing_run_id TEXT NOT NULL,
                        state TEXT NOT NULL,
                        correction_note TEXT,
                        failure_code TEXT,
                        failure_detail TEXT,
                        version INTEGER NOT NULL,
                        source_operation_id TEXT,
                        detail_json TEXT NOT NULL,
                        created_at INTEGER NOT NULL,
                        updated_at INTEGER NOT NULL
                    )
                    """.trimIndent(),
                )
                db.execSQL(
                    "CREATE INDEX IF NOT EXISTS " +
                        "index_node_reclassifications_workspace_id_node_id_updated_at " +
                        "ON node_reclassifications(workspace_id, node_id, updated_at)",
                )
                db.execSQL(
                    "CREATE UNIQUE INDEX IF NOT EXISTS " +
                        "index_node_reclassifications_workspace_id_source_operation_id " +
                        "ON node_reclassifications(workspace_id, source_operation_id)",
                )
            }
        }

        /** Labels may target any canonical catalogue node, not only phone-created places. */
        internal val MIGRATION_7_8 = object : Migration(7, 8) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL(
                    """
                    CREATE TABLE labels_new (
                        id TEXT NOT NULL PRIMARY KEY,
                        node_id TEXT,
                        token TEXT NOT NULL,
                        human_code TEXT NOT NULL,
                        payload TEXT NOT NULL,
                        payload_version INTEGER NOT NULL,
                        template_revision TEXT NOT NULL,
                        status TEXT NOT NULL,
                        sync_state TEXT NOT NULL,
                        created_at INTEGER NOT NULL,
                        revoked_at INTEGER
                    )
                    """.trimIndent(),
                )
                // Rebuild labels without its local-node FK; staging children avoids cascade loss
                // and version-dependent SQLite rewrites of temporary FK targets.
                db.execSQL(
                    """
                    INSERT INTO labels_new(
                        id, node_id, token, human_code, payload, payload_version,
                        template_revision, status, sync_state, created_at, revoked_at
                    ) SELECT
                        id, node_id, token, human_code, payload, payload_version,
                        template_revision, status, sync_state, created_at, revoked_at
                    FROM labels
                    """.trimIndent(),
                )
                db.execSQL(
                    "CREATE TEMP TABLE pandary_migration_7_8_print_jobs AS " +
                        "SELECT * FROM print_jobs",
                )
                db.execSQL(
                    "CREATE TEMP TABLE pandary_migration_7_8_print_attempts AS " +
                        "SELECT * FROM print_attempts",
                )

                db.execSQL("DROP TABLE print_attempts")
                db.execSQL("DROP TABLE print_jobs")
                db.execSQL("DROP TABLE labels")
                db.execSQL("ALTER TABLE labels_new RENAME TO labels")

                db.execSQL(
                    """
                    CREATE TABLE print_jobs (
                        id TEXT NOT NULL PRIMARY KEY,
                        server_id TEXT,
                        label_id TEXT,
                        printer_profile_id TEXT,
                        client_operation_id TEXT NOT NULL,
                        kind TEXT NOT NULL,
                        copies INTEGER NOT NULL,
                        state TEXT NOT NULL,
                        document_snapshot_json TEXT NOT NULL,
                        template_snapshot_json TEXT NOT NULL,
                        media_snapshot_json TEXT NOT NULL,
                        profile_snapshot_json TEXT NOT NULL,
                        content_sha256 TEXT NOT NULL,
                        attempt_count INTEGER NOT NULL,
                        lease_token TEXT,
                        lease_expires_at INTEGER,
                        printed_at INTEGER,
                        last_error_code TEXT,
                        last_error_detail TEXT,
                        sync_state TEXT NOT NULL,
                        created_at INTEGER NOT NULL,
                        updated_at INTEGER NOT NULL,
                        FOREIGN KEY(label_id) REFERENCES labels(id)
                            ON UPDATE NO ACTION ON DELETE SET NULL,
                        FOREIGN KEY(printer_profile_id) REFERENCES printer_profiles(id)
                            ON UPDATE NO ACTION ON DELETE SET NULL
                    )
                    """.trimIndent(),
                )
                db.execSQL(
                    """
                    CREATE TABLE print_attempts (
                        id TEXT NOT NULL PRIMARY KEY,
                        job_id TEXT NOT NULL,
                        sequence INTEGER NOT NULL,
                        state TEXT NOT NULL,
                        driver_key TEXT NOT NULL,
                        driver_version TEXT NOT NULL,
                        started_at INTEGER NOT NULL,
                        finished_at INTEGER,
                        bytes_sent INTEGER NOT NULL,
                        completion_confidence TEXT NOT NULL,
                        error_code TEXT,
                        error_detail TEXT,
                        diagnostics_json TEXT NOT NULL,
                        FOREIGN KEY(job_id) REFERENCES print_jobs(id)
                            ON UPDATE NO ACTION ON DELETE CASCADE
                    )
                    """.trimIndent(),
                )
                db.execSQL(
                    """
                    INSERT INTO print_jobs(
                        id, server_id, label_id, printer_profile_id, client_operation_id,
                        kind, copies, state, document_snapshot_json, template_snapshot_json,
                        media_snapshot_json, profile_snapshot_json, content_sha256, attempt_count,
                        lease_token, lease_expires_at, printed_at, last_error_code, last_error_detail,
                        sync_state, created_at, updated_at
                    ) SELECT
                        id, server_id, label_id, printer_profile_id, client_operation_id,
                        kind, copies, state, document_snapshot_json, template_snapshot_json,
                        media_snapshot_json, profile_snapshot_json, content_sha256, attempt_count,
                        lease_token, lease_expires_at, printed_at, last_error_code, last_error_detail,
                        sync_state, created_at, updated_at
                    FROM temp.pandary_migration_7_8_print_jobs
                    """.trimIndent(),
                )
                db.execSQL(
                    """
                    INSERT INTO print_attempts(
                        id, job_id, sequence, state, driver_key, driver_version, started_at,
                        finished_at, bytes_sent, completion_confidence, error_code, error_detail,
                        diagnostics_json
                    ) SELECT
                        id, job_id, sequence, state, driver_key, driver_version, started_at,
                        finished_at, bytes_sent, completion_confidence, error_code, error_detail,
                        diagnostics_json
                    FROM temp.pandary_migration_7_8_print_attempts
                    """.trimIndent(),
                )
                db.execSQL("DROP TABLE temp.pandary_migration_7_8_print_attempts")
                db.execSQL("DROP TABLE temp.pandary_migration_7_8_print_jobs")
                db.execSQL("CREATE UNIQUE INDEX index_labels_token ON labels(token)")
                db.execSQL("CREATE UNIQUE INDEX index_labels_human_code ON labels(human_code)")
                db.execSQL("CREATE INDEX index_labels_node_id_status ON labels(node_id, status)")
                db.execSQL("CREATE INDEX index_print_jobs_label_id ON print_jobs(label_id)")
                db.execSQL(
                    "CREATE INDEX index_print_jobs_printer_profile_id " +
                        "ON print_jobs(printer_profile_id)",
                )
                db.execSQL(
                    "CREATE INDEX index_print_jobs_state_created_at " +
                        "ON print_jobs(state, created_at)",
                )
                db.execSQL(
                    "CREATE UNIQUE INDEX index_print_jobs_client_operation_id " +
                        "ON print_jobs(client_operation_id)",
                )
                db.execSQL(
                    "CREATE UNIQUE INDEX index_print_attempts_job_id_sequence " +
                        "ON print_attempts(job_id, sequence)",
                )
                db.execSQL("CREATE INDEX index_print_attempts_job_id ON print_attempts(job_id)")
            }
        }

        internal val MIGRATION_8_9 = object : Migration(8, 9) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL(
                    """
                    CREATE TABLE IF NOT EXISTS attribute_definitions (
                        workspace_id TEXT NOT NULL,
                        stable_key TEXT NOT NULL,
                        definition_id TEXT NOT NULL,
                        revision INTEGER NOT NULL,
                        display_name TEXT NOT NULL,
                        value_type TEXT NOT NULL,
                        value_schema_json TEXT NOT NULL,
                        facetable INTEGER NOT NULL,
                        searchable INTEGER NOT NULL,
                        display_priority INTEGER NOT NULL,
                        search_weight REAL NOT NULL,
                        applicable_kind_keys_json TEXT NOT NULL,
                        is_system INTEGER NOT NULL,
                        retired_at TEXT,
                        mutation_pin_supported INTEGER NOT NULL,
                        PRIMARY KEY(workspace_id, stable_key)
                    )
                    """.trimIndent(),
                )
                db.execSQL(
                    "CREATE INDEX IF NOT EXISTS " +
                        "index_attribute_definitions_workspace_id_display_priority_display_name " +
                        "ON attribute_definitions(workspace_id, display_priority, display_name)",
                )
            }
        }

        /**
         * Version 9 persisted only captures that were immediately ready to enqueue.
         * Those historical rows therefore remain finalized; only version-10 code can
         * create a locally durable draft.
         */
        internal val MIGRATION_9_10 = object : Migration(9, 10) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL(
                    "ALTER TABLE captures ADD COLUMN persistence_state TEXT NOT NULL " +
                        "DEFAULT 'Finalized'",
                )
                db.execSQL(
                    "ALTER TABLE captures ADD COLUMN processing_timing TEXT NOT NULL " +
                        "DEFAULT 'Now'",
                )
                db.execSQL(
                    "ALTER TABLE captures ADD COLUMN processing_intent TEXT NOT NULL " +
                        "DEFAULT 'default'",
                )
                db.execSQL(
                    "CREATE INDEX IF NOT EXISTS index_captures_workspace_id_persistence_state " +
                        "ON captures(workspace_id, persistence_state)",
                )
            }
        }

        /**
         * Printing used to be phone-global.  That made it possible for a later
         * workspace switch to render or lease the previous workspace's jobs.  The
         * active-workspace setting is the only durable identity available to a
         * version-10 database, so it is the sole safe adoption source.  When it is
         * absent, legacy rows remain durable but quarantined: normal DAO methods
         * require a real workspace and can never select this sentinel.
         */
        internal val MIGRATION_10_11 = object : Migration(10, 11) {
            override fun migrate(db: SupportSQLiteDatabase) {
                // Room runs migrations with foreign-key enforcement temporarily
                // disabled. On SQLite versions that retain the legacy ALTER TABLE
                // behaviour, renaming the rebuilt parent tables would therefore
                // leave child constraints pointing at their temporary `_new`
                // names. Force modern rename semantics for this connection so the
                // persisted constraints follow each parent to its final name.
                db.execSQL("PRAGMA legacy_alter_table = OFF")

                val workspace = """
                    COALESCE(
                        NULLIF(TRIM((
                            SELECT value FROM app_settings
                            WHERE `key` = 'active_workspace_id' LIMIT 1
                        )), ''),
                        '__pandary_quarantined_legacy_printing__'
                    )
                """.trimIndent().replace("\n", " ").replace(Regex("\\s+"), " ")

                db.execSQL(
                    """
                    CREATE TABLE printer_media_profiles_new (
                        id TEXT NOT NULL PRIMARY KEY,
                        workspace_id TEXT NOT NULL,
                        stable_key TEXT NOT NULL,
                        display_name TEXT NOT NULL,
                        media_type TEXT NOT NULL,
                        shape TEXT NOT NULL,
                        width_mm REAL NOT NULL,
                        height_mm REAL,
                        gap_mm REAL NOT NULL,
                        preferred_rotation TEXT NOT NULL,
                        source_catalog_key TEXT,
                        archived_at INTEGER,
                        sync_state TEXT NOT NULL,
                        updated_at INTEGER NOT NULL
                    )
                    """.trimIndent(),
                )
                db.execSQL(
                    """
                    CREATE TABLE label_template_revisions_new (
                        id TEXT NOT NULL PRIMARY KEY,
                        workspace_id TEXT NOT NULL,
                        stable_key TEXT NOT NULL,
                        revision INTEGER NOT NULL,
                        display_name TEXT NOT NULL,
                        layout_family TEXT NOT NULL,
                        specification_json TEXT NOT NULL,
                        lifecycle_state TEXT NOT NULL,
                        sync_state TEXT NOT NULL,
                        created_at INTEGER NOT NULL
                    )
                    """.trimIndent(),
                )
                db.execSQL(
                    """
                    CREATE TABLE print_agents_new (
                        id TEXT NOT NULL PRIMARY KEY,
                        workspace_id TEXT NOT NULL,
                        device_id TEXT NOT NULL,
                        display_name TEXT NOT NULL,
                        catalog_revision TEXT NOT NULL,
                        supported_driver_keys_json TEXT NOT NULL,
                        capabilities_json TEXT NOT NULL,
                        status TEXT NOT NULL,
                        last_seen_at INTEGER,
                        sync_state TEXT NOT NULL
                    )
                    """.trimIndent(),
                )
                db.execSQL(
                    """
                    CREATE TABLE printer_profiles_new (
                        id TEXT NOT NULL PRIMARY KEY,
                        workspace_id TEXT NOT NULL,
                        display_name TEXT NOT NULL,
                        catalog_model_key TEXT NOT NULL,
                        catalog_revision TEXT NOT NULL,
                        media_profile_id TEXT,
                        catalog_media_key TEXT,
                        assigned_agent_id TEXT,
                        default_template_key TEXT NOT NULL,
                        default_template_revision INTEGER NOT NULL,
                        setting_overrides_json TEXT NOT NULL,
                        version INTEGER NOT NULL,
                        lifecycle_state TEXT NOT NULL,
                        last_test_status TEXT NOT NULL,
                        last_tested_at INTEGER,
                        simulation_only INTEGER NOT NULL,
                        sync_state TEXT NOT NULL,
                        created_at INTEGER NOT NULL,
                        updated_at INTEGER NOT NULL,
                        FOREIGN KEY(workspace_id, media_profile_id)
                            REFERENCES printer_media_profiles_new(workspace_id, id)
                            ON UPDATE NO ACTION ON DELETE NO ACTION,
                        FOREIGN KEY(workspace_id, assigned_agent_id)
                            REFERENCES print_agents_new(workspace_id, id)
                            ON UPDATE NO ACTION ON DELETE NO ACTION
                    )
                    """.trimIndent(),
                )
                db.execSQL(
                    """
                    CREATE TABLE printer_bindings_new (
                        id TEXT NOT NULL PRIMARY KEY,
                        workspace_id TEXT NOT NULL,
                        profile_id TEXT,
                        transport TEXT NOT NULL,
                        device_address TEXT NOT NULL,
                        display_name TEXT,
                        association_id INTEGER,
                        bond_state INTEGER NOT NULL,
                        lifecycle_state TEXT NOT NULL,
                        inspection_status TEXT NOT NULL,
                        diagnostic_json TEXT,
                        candidate_model_keys_json TEXT NOT NULL,
                        last_error TEXT,
                        last_seen_at INTEGER,
                        created_at INTEGER NOT NULL,
                        updated_at INTEGER NOT NULL,
                        FOREIGN KEY(workspace_id, profile_id)
                            REFERENCES printer_profiles_new(workspace_id, id)
                            ON UPDATE NO ACTION ON DELETE NO ACTION
                    )
                    """.trimIndent(),
                )
                db.execSQL(
                    """
                    CREATE TABLE labels_new (
                        id TEXT NOT NULL PRIMARY KEY,
                        workspace_id TEXT NOT NULL,
                        node_id TEXT,
                        token TEXT NOT NULL,
                        human_code TEXT NOT NULL,
                        payload TEXT NOT NULL,
                        payload_version INTEGER NOT NULL,
                        template_revision TEXT NOT NULL,
                        status TEXT NOT NULL,
                        sync_state TEXT NOT NULL,
                        created_at INTEGER NOT NULL,
                        revoked_at INTEGER
                    )
                    """.trimIndent(),
                )
                db.execSQL(
                    """
                    CREATE TABLE print_jobs_new (
                        id TEXT NOT NULL PRIMARY KEY,
                        workspace_id TEXT NOT NULL,
                        server_id TEXT,
                        label_id TEXT,
                        printer_profile_id TEXT,
                        client_operation_id TEXT NOT NULL,
                        kind TEXT NOT NULL,
                        copies INTEGER NOT NULL,
                        state TEXT NOT NULL,
                        document_snapshot_json TEXT NOT NULL,
                        template_snapshot_json TEXT NOT NULL,
                        media_snapshot_json TEXT NOT NULL,
                        profile_snapshot_json TEXT NOT NULL,
                        content_sha256 TEXT NOT NULL,
                        attempt_count INTEGER NOT NULL,
                        lease_token TEXT,
                        lease_expires_at INTEGER,
                        printed_at INTEGER,
                        last_error_code TEXT,
                        last_error_detail TEXT,
                        sync_state TEXT NOT NULL,
                        created_at INTEGER NOT NULL,
                        updated_at INTEGER NOT NULL,
                        FOREIGN KEY(workspace_id, label_id) REFERENCES labels_new(workspace_id, id)
                            ON UPDATE NO ACTION ON DELETE NO ACTION,
                        FOREIGN KEY(workspace_id, printer_profile_id)
                            REFERENCES printer_profiles_new(workspace_id, id)
                            ON UPDATE NO ACTION ON DELETE NO ACTION
                    )
                    """.trimIndent(),
                )
                db.execSQL(
                    """
                    CREATE TABLE print_attempts_new (
                        id TEXT NOT NULL PRIMARY KEY,
                        workspace_id TEXT NOT NULL,
                        job_id TEXT NOT NULL,
                        sequence INTEGER NOT NULL,
                        state TEXT NOT NULL,
                        driver_key TEXT NOT NULL,
                        driver_version TEXT NOT NULL,
                        started_at INTEGER NOT NULL,
                        finished_at INTEGER,
                        bytes_sent INTEGER NOT NULL,
                        completion_confidence TEXT NOT NULL,
                        error_code TEXT,
                        error_detail TEXT,
                        diagnostics_json TEXT NOT NULL,
                        FOREIGN KEY(workspace_id, job_id) REFERENCES print_jobs_new(workspace_id, id)
                            ON UPDATE NO ACTION ON DELETE CASCADE
                    )
                    """.trimIndent(),
                )

                // Composite parent keys make workspace membership part of every
                // printing relationship, not merely a query convention.
                db.execSQL(
                    "CREATE UNIQUE INDEX index_printer_media_profiles_workspace_id_id " +
                        "ON printer_media_profiles_new(workspace_id, id)",
                )
                db.execSQL(
                    "CREATE UNIQUE INDEX index_print_agents_workspace_id_id " +
                        "ON print_agents_new(workspace_id, id)",
                )
                db.execSQL(
                    "CREATE UNIQUE INDEX index_printer_profiles_workspace_id_id " +
                        "ON printer_profiles_new(workspace_id, id)",
                )
                db.execSQL(
                    "CREATE UNIQUE INDEX index_labels_workspace_id_id " +
                        "ON labels_new(workspace_id, id)",
                )
                db.execSQL(
                    "CREATE UNIQUE INDEX index_print_jobs_workspace_id_id " +
                        "ON print_jobs_new(workspace_id, id)",
                )

                db.execSQL(
                    """INSERT INTO printer_media_profiles_new(
                        id, workspace_id, stable_key, display_name, media_type, shape, width_mm,
                        height_mm, gap_mm, preferred_rotation, source_catalog_key, archived_at,
                        sync_state, updated_at
                    ) SELECT id, $workspace, stable_key, display_name, media_type, shape, width_mm,
                        height_mm, gap_mm, preferred_rotation, source_catalog_key, archived_at,
                        sync_state, updated_at FROM printer_media_profiles
                    """.trimIndent(),
                )
                db.execSQL(
                    """INSERT INTO label_template_revisions_new(
                        id, workspace_id, stable_key, revision, display_name, layout_family,
                        specification_json, lifecycle_state, sync_state, created_at
                    ) SELECT id, $workspace, stable_key, revision, display_name, layout_family,
                        specification_json, lifecycle_state, sync_state, created_at
                    FROM label_template_revisions
                    """.trimIndent(),
                )
                db.execSQL(
                    """INSERT INTO print_agents_new(
                        id, workspace_id, device_id, display_name, catalog_revision,
                        supported_driver_keys_json, capabilities_json, status, last_seen_at, sync_state
                    ) SELECT id, $workspace, device_id, display_name, catalog_revision,
                        supported_driver_keys_json, capabilities_json, status, last_seen_at, sync_state
                    FROM print_agents
                    """.trimIndent(),
                )
                db.execSQL(
                    """INSERT INTO printer_profiles_new(
                        id, workspace_id, display_name, catalog_model_key, catalog_revision,
                        media_profile_id, catalog_media_key, assigned_agent_id, default_template_key,
                        default_template_revision, setting_overrides_json, version, lifecycle_state,
                        last_test_status, last_tested_at, simulation_only, sync_state, created_at, updated_at
                    ) SELECT id, $workspace, display_name, catalog_model_key, catalog_revision,
                        media_profile_id, catalog_media_key, assigned_agent_id, default_template_key,
                        default_template_revision, setting_overrides_json, version, lifecycle_state,
                        last_test_status, last_tested_at, simulation_only, sync_state, created_at, updated_at
                    FROM printer_profiles
                    """.trimIndent(),
                )
                db.execSQL(
                    """INSERT INTO printer_bindings_new(
                        id, workspace_id, profile_id, transport, device_address, display_name,
                        association_id, bond_state, lifecycle_state, inspection_status, diagnostic_json,
                        candidate_model_keys_json, last_error, last_seen_at, created_at, updated_at
                    ) SELECT id, $workspace, profile_id, transport, device_address, display_name,
                        association_id, bond_state, lifecycle_state, inspection_status, diagnostic_json,
                        candidate_model_keys_json, last_error, last_seen_at, created_at, updated_at
                    FROM printer_bindings
                    """.trimIndent(),
                )
                db.execSQL(
                    """INSERT INTO labels_new(
                        id, workspace_id, node_id, token, human_code, payload, payload_version,
                        template_revision, status, sync_state, created_at, revoked_at
                    ) SELECT id, $workspace, node_id, token, human_code, payload, payload_version,
                        template_revision, status, sync_state, created_at, revoked_at FROM labels"""
                        .trimIndent(),
                )
                db.execSQL(
                    """INSERT INTO print_jobs_new(
                        id, workspace_id, server_id, label_id, printer_profile_id,
                        client_operation_id, kind, copies, state, document_snapshot_json,
                        template_snapshot_json, media_snapshot_json, profile_snapshot_json,
                        content_sha256, attempt_count, lease_token, lease_expires_at, printed_at,
                        last_error_code, last_error_detail, sync_state, created_at, updated_at
                    ) SELECT id, $workspace, server_id, label_id, printer_profile_id,
                        client_operation_id, kind, copies, state, document_snapshot_json,
                        template_snapshot_json, media_snapshot_json, profile_snapshot_json,
                        content_sha256, attempt_count, lease_token, lease_expires_at, printed_at,
                        last_error_code, last_error_detail, sync_state, created_at, updated_at
                    FROM print_jobs
                    """.trimIndent(),
                )
                db.execSQL(
                    """INSERT INTO print_attempts_new(
                        id, workspace_id, job_id, sequence, state, driver_key, driver_version,
                        started_at, finished_at, bytes_sent, completion_confidence, error_code,
                        error_detail, diagnostics_json
                    ) SELECT id, $workspace, job_id, sequence, state, driver_key, driver_version,
                        started_at, finished_at, bytes_sent, completion_confidence, error_code,
                        error_detail, diagnostics_json FROM print_attempts
                    """.trimIndent(),
                )

                db.execSQL("DROP TABLE print_attempts")
                db.execSQL("DROP TABLE print_jobs")
                db.execSQL("DROP TABLE printer_bindings")
                db.execSQL("DROP TABLE printer_profiles")
                db.execSQL("DROP TABLE labels")
                db.execSQL("DROP TABLE print_agents")
                db.execSQL("DROP TABLE printer_media_profiles")
                db.execSQL("DROP TABLE label_template_revisions")
                db.execSQL(
                    "ALTER TABLE printer_media_profiles_new RENAME TO printer_media_profiles",
                )
                db.execSQL(
                    "ALTER TABLE label_template_revisions_new RENAME TO label_template_revisions",
                )
                db.execSQL("ALTER TABLE print_agents_new RENAME TO print_agents")
                db.execSQL("ALTER TABLE printer_profiles_new RENAME TO printer_profiles")
                db.execSQL("ALTER TABLE printer_bindings_new RENAME TO printer_bindings")
                db.execSQL("ALTER TABLE labels_new RENAME TO labels")
                db.execSQL("ALTER TABLE print_jobs_new RENAME TO print_jobs")
                db.execSQL("ALTER TABLE print_attempts_new RENAME TO print_attempts")

                db.execSQL(
                    "CREATE UNIQUE INDEX index_printer_media_profiles_workspace_id_stable_key " +
                        "ON printer_media_profiles(workspace_id, stable_key)",
                )
                db.execSQL(
                    "CREATE UNIQUE INDEX index_label_template_revisions_workspace_id_" +
                        "stable_key_revision " +
                        "ON label_template_revisions(workspace_id, stable_key, revision)",
                )
                db.execSQL(
                    "CREATE UNIQUE INDEX index_print_agents_workspace_id_device_id " +
                        "ON print_agents(workspace_id, device_id)",
                )
                db.execSQL(
                    "CREATE INDEX index_printer_profiles_media_profile_id " +
                        "ON printer_profiles(media_profile_id)",
                )
                db.execSQL(
                    "CREATE INDEX index_printer_profiles_assigned_agent_id " +
                        "ON printer_profiles(assigned_agent_id)",
                )
                db.execSQL(
                    "CREATE INDEX index_printer_profiles_workspace_id_media_profile_id " +
                        "ON printer_profiles(workspace_id, media_profile_id)",
                )
                db.execSQL(
                    "CREATE INDEX index_printer_profiles_workspace_id_assigned_agent_id " +
                        "ON printer_profiles(workspace_id, assigned_agent_id)",
                )
                db.execSQL(
                    "CREATE INDEX index_printer_bindings_profile_id " +
                        "ON printer_bindings(profile_id)",
                )
                db.execSQL(
                    "CREATE UNIQUE INDEX index_printer_bindings_workspace_id_device_address " +
                        "ON printer_bindings(workspace_id, device_address)",
                )
                db.execSQL(
                    "CREATE UNIQUE INDEX index_printer_bindings_workspace_id_profile_id " +
                        "ON printer_bindings(workspace_id, profile_id)",
                )
                db.execSQL(
                    "CREATE UNIQUE INDEX index_labels_workspace_id_token " +
                        "ON labels(workspace_id, token)",
                )
                db.execSQL(
                    "CREATE UNIQUE INDEX index_labels_workspace_id_human_code " +
                        "ON labels(workspace_id, human_code)",
                )
                db.execSQL(
                    "CREATE INDEX index_labels_workspace_id_node_id_status " +
                        "ON labels(workspace_id, node_id, status)",
                )
                db.execSQL(
                    "CREATE INDEX index_print_jobs_label_id ON print_jobs(label_id)",
                )
                db.execSQL(
                    "CREATE INDEX index_print_jobs_printer_profile_id " +
                        "ON print_jobs(printer_profile_id)",
                )
                db.execSQL(
                    "CREATE INDEX index_print_jobs_workspace_id_label_id " +
                        "ON print_jobs(workspace_id, label_id)",
                )
                db.execSQL(
                    "CREATE INDEX index_print_jobs_workspace_id_printer_profile_id " +
                        "ON print_jobs(workspace_id, printer_profile_id)",
                )
                db.execSQL(
                    "CREATE INDEX index_print_jobs_workspace_id_state_created_at " +
                        "ON print_jobs(workspace_id, state, created_at)",
                )
                db.execSQL(
                    "CREATE UNIQUE INDEX index_print_jobs_workspace_id_client_operation_id " +
                        "ON print_jobs(workspace_id, client_operation_id)",
                )
                db.execSQL(
                    "CREATE UNIQUE INDEX index_print_jobs_workspace_id_server_id " +
                        "ON print_jobs(workspace_id, server_id)",
                )
                db.execSQL(
                    "CREATE INDEX index_print_attempts_job_id ON print_attempts(job_id)",
                )
                db.execSQL(
                    "CREATE UNIQUE INDEX index_print_attempts_workspace_id_job_id_sequence " +
                        "ON print_attempts(workspace_id, job_id, sequence)",
                )
                db.execSQL(
                    "CREATE INDEX index_print_attempts_workspace_id_job_id " +
                        "ON print_attempts(workspace_id, job_id)",
                )

                // The hardware device ID is installation-global. The rest of the
                // print keys are copied into a workspace namespace, or a quarantined
                // one when v10 never recorded an active workspace.
                val workspaceSetting = """
                    COALESCE(NULLIF(TRIM((SELECT value FROM app_settings
                    WHERE `key` = 'active_workspace_id' LIMIT 1)), ''),
                    '__pandary_quarantined_legacy_printing__')
                """.trimIndent().replace("\n", " ").replace(Regex("\\s+"), " ")
                listOf(
                    "printing_local_agent_id",
                    "printing_default_profile_id",
                    "printing_policy_mode",
                    "printing_policy_copies",
                    "printing_policy_version",
                ).forEach { key ->
                    db.execSQL(
                        """
                        INSERT OR REPLACE INTO app_settings(`key`, value)
                        SELECT 'printing/' || $workspaceSetting || '/$key', value
                        FROM app_settings WHERE `key` = '$key'
                        """.trimIndent(),
                    )
                }
                db.execSQL(
                    "DELETE FROM app_settings WHERE `key` IN (" +
                        "'printing_local_agent_id', 'printing_default_profile_id', " +
                        "'printing_policy_mode', 'printing_policy_copies', 'printing_policy_version')",
                )
            }
        }

        /**
         * Pre-12 deleted cache rows came from a nonauthoritative 404 and used the
         * phone clock as if it were deletion metadata. They remain
         * hidden, but become an explicitly nonauthoritative missing marker.
         */
        internal val MIGRATION_11_12 = object : Migration(11, 12) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL(
                    """
                    CREATE TABLE synced_nodes_new (
                        id TEXT NOT NULL,
                        workspace_id TEXT NOT NULL,
                        parent_id TEXT,
                        kind_key TEXT NOT NULL,
                        title TEXT,
                        record_state TEXT NOT NULL,
                        version INTEGER NOT NULL,
                        representative_media_id TEXT,
                        detail_json TEXT NOT NULL,
                        archived_at INTEGER,
                        deleted_at INTEGER,
                        tombstone_id TEXT,
                        tombstone_deletion_version INTEGER,
                        tombstone_purge_after INTEGER,
                        updated_at INTEGER NOT NULL,
                        PRIMARY KEY(workspace_id, id)
                    )
                    """.trimIndent(),
                )
                db.execSQL(
                    """
                    INSERT INTO synced_nodes_new(
                        id, workspace_id, parent_id, kind_key, title, record_state, version,
                        representative_media_id, detail_json, archived_at, deleted_at,
                        tombstone_id, tombstone_deletion_version, tombstone_purge_after, updated_at
                    )
                    SELECT id, workspace_id,
                        CASE WHEN lower(trim(record_state)) = 'deleted' THEN NULL ELSE parent_id END,
                        CASE WHEN lower(trim(record_state)) = 'deleted' THEN 'unknown' ELSE kind_key END,
                        CASE WHEN lower(trim(record_state)) = 'deleted' THEN NULL ELSE title END,
                        CASE WHEN lower(trim(record_state)) = 'deleted' THEN 'missing' ELSE record_state END,
                        version,
                        CASE WHEN lower(trim(record_state)) = 'deleted' THEN NULL ELSE representative_media_id END,
                        CASE WHEN lower(trim(record_state)) = 'deleted' THEN '{}' ELSE detail_json END,
                        archived_at,
                        CASE WHEN lower(trim(record_state)) = 'deleted' THEN NULL ELSE deleted_at END,
                        NULL, NULL, NULL, updated_at
                    FROM synced_nodes
                    """.trimIndent(),
                )
                db.execSQL("DROP TABLE synced_nodes")
                db.execSQL("ALTER TABLE synced_nodes_new RENAME TO synced_nodes")
                db.execSQL(
                    "CREATE INDEX index_synced_nodes_workspace_id_parent_id " +
                        "ON synced_nodes(workspace_id, parent_id)",
                )
                db.execSQL(
                    "CREATE INDEX index_synced_nodes_workspace_id_record_state " +
                        "ON synced_nodes(workspace_id, record_state)",
                )
            }
        }

        /** Adds only the local, immutable cross-workspace capture-copy foundation. */
        internal val MIGRATION_12_13 = object : Migration(12, 13) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL(
                    """
                    CREATE TABLE IF NOT EXISTS capture_recovery_plans (
                        id TEXT NOT NULL PRIMARY KEY,
                        target_workspace_id TEXT NOT NULL,
                        target_location_id TEXT NOT NULL,
                        source_workspace_id TEXT NOT NULL,
                        source_capture_id TEXT NOT NULL,
                        source_location_id TEXT NOT NULL,
                        source_mode TEXT NOT NULL,
                        source_title TEXT NOT NULL,
                        source_text_note TEXT,
                        source_quantity INTEGER,
                        source_created_at INTEGER NOT NULL,
                        source_manifest_sha256 TEXT NOT NULL,
                        target_batch_id TEXT NOT NULL,
                        target_client_operation_id TEXT NOT NULL,
                        target_entry_id TEXT NOT NULL,
                        target_client_entry_id TEXT NOT NULL,
                        target_node_id TEXT NOT NULL,
                        target_observation_id TEXT NOT NULL,
                        processing_intent TEXT NOT NULL,
                        state TEXT NOT NULL,
                        created_at INTEGER NOT NULL,
                        updated_at INTEGER NOT NULL
                    )
                    """.trimIndent(),
                )
                db.execSQL(
                    "CREATE UNIQUE INDEX IF NOT EXISTS " +
                        "index_capture_recovery_plans_target_workspace_id_source_workspace_id_" +
                        "source_capture_id " +
                        "ON capture_recovery_plans(target_workspace_id, source_workspace_id, source_capture_id)",
                )
                db.execSQL(
                    "CREATE INDEX IF NOT EXISTS index_capture_recovery_plans_target_workspace_id_" +
                        "state_created_at " +
                        "ON capture_recovery_plans(target_workspace_id, state, created_at)",
                )
                db.execSQL(
                    """
                    CREATE TABLE IF NOT EXISTS capture_recovery_media (
                        id TEXT NOT NULL PRIMARY KEY,
                        plan_id TEXT NOT NULL,
                        source_media_id TEXT NOT NULL,
                        client_upload_id TEXT NOT NULL,
                        media_kind TEXT NOT NULL,
                        position INTEGER NOT NULL,
                        source_path TEXT NOT NULL,
                        mime_type TEXT NOT NULL,
                        sha256 TEXT NOT NULL,
                        byte_size INTEGER NOT NULL,
                        created_at INTEGER NOT NULL,
                        FOREIGN KEY(plan_id) REFERENCES capture_recovery_plans(id)
                            ON UPDATE NO ACTION ON DELETE CASCADE
                    )
                    """.trimIndent(),
                )
                db.execSQL(
                    "CREATE UNIQUE INDEX IF NOT EXISTS " +
                        "index_capture_recovery_media_plan_id_media_kind_position " +
                        "ON capture_recovery_media(plan_id, media_kind, position)",
                )
                db.execSQL(
                    "CREATE INDEX IF NOT EXISTS index_capture_recovery_media_plan_id " +
                        "ON capture_recovery_media(plan_id)",
                )
                db.execSQL(
                    "CREATE UNIQUE INDEX IF NOT EXISTS index_capture_recovery_media_" +
                        "client_upload_id " +
                        "ON capture_recovery_media(client_upload_id)",
                )
            }
        }

        /**
         * Adds server-authoritative virtual collection caches and an independent
         * desired-intent journal. Existing node caches remain valid and have no
         * collection memberships until the next authoritative refresh.
         */
        internal val MIGRATION_13_14 = object : Migration(13, 14) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL(
                    "ALTER TABLE synced_nodes ADD COLUMN collection_membership_version INTEGER NOT NULL DEFAULT 0",
                )
                db.execSQL(
                    """
                    CREATE TABLE IF NOT EXISTS collections (
                        authority_key TEXT NOT NULL,
                        workspace_id TEXT NOT NULL,
                        id TEXT NOT NULL,
                        display_name TEXT NOT NULL,
                        version INTEGER NOT NULL,
                        archived_at INTEGER,
                        updated_at INTEGER NOT NULL,
                        PRIMARY KEY(authority_key, workspace_id, id)
                    )
                    """.trimIndent(),
                )
                db.execSQL(
                    "CREATE INDEX IF NOT EXISTS index_collections_authority_key_workspace_id_" +
                        "archived_at " +
                        "ON collections(authority_key, workspace_id, archived_at)",
                )
                db.execSQL(
                    "CREATE INDEX IF NOT EXISTS index_collections_authority_key_workspace_id_" +
                        "display_name " +
                        "ON collections(authority_key, workspace_id, display_name)",
                )
                db.execSQL(
                    """
                    CREATE TABLE IF NOT EXISTS node_collection_memberships (
                        authority_key TEXT NOT NULL,
                        workspace_id TEXT NOT NULL,
                        node_id TEXT NOT NULL,
                        collection_id TEXT NOT NULL,
                        collection_name TEXT NOT NULL,
                        collection_archived_at INTEGER,
                        accepted_at INTEGER NOT NULL,
                        PRIMARY KEY(authority_key, workspace_id, node_id, collection_id)
                    )
                    """.trimIndent(),
                )
                db.execSQL(
                    "CREATE INDEX IF NOT EXISTS index_node_collection_memberships_authority_key_" +
                        "workspace_id_node_id " +
                        "ON node_collection_memberships(authority_key, workspace_id, node_id)",
                )
                db.execSQL(
                    "CREATE INDEX IF NOT EXISTS index_node_collection_memberships_authority_key_" +
                        "workspace_id_collection_id " +
                        "ON node_collection_memberships(authority_key, workspace_id, collection_id)",
                )
                db.execSQL(
                    """
                    CREATE TABLE IF NOT EXISTS node_collection_intents (
                        authority_key TEXT NOT NULL,
                        workspace_id TEXT NOT NULL,
                        node_id TEXT NOT NULL,
                        desired_collection_ids_json TEXT NOT NULL,
                        expected_membership_version INTEGER NOT NULL,
                        state TEXT NOT NULL,
                        outbox_id TEXT NOT NULL,
                        last_error TEXT,
                        updated_at INTEGER NOT NULL,
                        PRIMARY KEY(authority_key, workspace_id, node_id)
                    )
                    """.trimIndent(),
                )
                db.execSQL(
                    "CREATE INDEX IF NOT EXISTS index_node_collection_intents_authority_key_" +
                        "workspace_id_state " +
                        "ON node_collection_intents(authority_key, workspace_id, state)",
                )
                db.execSQL(
                    "CREATE UNIQUE INDEX IF NOT EXISTS index_node_collection_intents_outbox_id " +
                        "ON node_collection_intents(outbox_id)",
                )
            }
        }
        internal val MIGRATION_14_15 = object : Migration(14, 15) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL("ALTER TABLE captures ADD COLUMN target_node_id TEXT")
                db.execSQL("ALTER TABLE captures ADD COLUMN target_node_title TEXT")
                db.execSQL("ALTER TABLE captures ADD COLUMN target_authority_key TEXT")
            }
        }

        internal val MIGRATION_15_16 = object : Migration(15, 16) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL(
                    """
                    CREATE TABLE IF NOT EXISTS category_cache (
                        authority_key TEXT NOT NULL,
                        workspace_id TEXT NOT NULL,
                        id TEXT NOT NULL,
                        parent_id TEXT,
                        stable_key TEXT NOT NULL,
                        display_name TEXT NOT NULL,
                        full_path_json TEXT NOT NULL,
                        revision INTEGER NOT NULL,
                        sort_order INTEGER NOT NULL,
                        archived_at TEXT,
                        origin TEXT NOT NULL,
                        governance_state TEXT NOT NULL,
                        PRIMARY KEY(authority_key, workspace_id, id)
                    )
                    """.trimIndent(),
                )
                db.execSQL(
                    "CREATE INDEX IF NOT EXISTS " +
                        "index_category_cache_authority_key_workspace_id_sort_order " +
                        "ON category_cache(authority_key, workspace_id, sort_order)",
                )
            }
        }
    }
}
