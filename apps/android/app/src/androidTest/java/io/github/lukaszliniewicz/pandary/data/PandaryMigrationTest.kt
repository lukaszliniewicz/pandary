package io.github.lukaszliniewicz.pandary.data

import androidx.room.testing.MigrationTestHelper
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import io.github.lukaszliniewicz.pandary.data.local.PandaryDatabase
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class PandaryMigrationTest {
    @get:Rule
    val helper = MigrationTestHelper(
        InstrumentationRegistry.getInstrumentation(),
        PandaryDatabase::class.java,
    )

    @Test
    fun migrationOneToTwoPreservesTheFirstPhotoAsOrderedEvidence() {
        val databaseName = "pandary-migration-one-to-two"
        helper.createDatabase(databaseName, 1).apply {
            execSQL(
                """
                INSERT INTO captures(
                    id, location_id, mode, title, text_note, photo_path, audio_path,
                    created_at, updated_at, sync_state
                ) VALUES (
                    'capture-1', 'garage', 'Snap', 'Old wrench', NULL,
                    '/captures/wrench.jpg', NULL, 1, 1, 'Pending'
                )
                """.trimIndent(),
            )
            close()
        }

        helper.runMigrationsAndValidate(
            databaseName,
            2,
            true,
            PandaryDatabase.MIGRATION_1_2,
        ).apply {
            query("SELECT quantity FROM captures WHERE id = 'capture-1'").use { cursor ->
                assertTrue(cursor.moveToFirst())
                assertNull(cursor.getString(0))
            }
            query(
                "SELECT position, path FROM capture_photos WHERE capture_id = 'capture-1'",
            ).use { cursor ->
                assertTrue(cursor.moveToFirst())
                assertEquals(0, cursor.getInt(0))
                assertEquals("/captures/wrench.jpg", cursor.getString(1))
            }
            close()
        }
    }

    @Test
    fun migrationTwoToThreeAddsDurablePrintingWithoutChangingCaptures() {
        val databaseName = "pandary-migration-two-to-three"
        helper.createDatabase(databaseName, 2).apply {
            execSQL(
                """
                INSERT INTO locations(
                    id, parent_id, parent_scope, name, normalized_name, kind,
                    marker_strategy, short_code, created_at
                ) VALUES (
                    'garage', NULL, '__pandary_root__', 'Garage', 'garage', 'Garage',
                    'MarkLater', 'PND-00000-00000-0', 1
                )
                """.trimIndent(),
            )
            close()
        }

        helper.runMigrationsAndValidate(
            databaseName,
            3,
            true,
            PandaryDatabase.MIGRATION_2_3,
        ).apply {
            query("PRAGMA foreign_key_check").use { cursor ->
                assertTrue(!cursor.moveToFirst())
            }
            query("SELECT name FROM locations WHERE id = 'garage'").use { cursor ->
                assertTrue(cursor.moveToFirst())
                assertEquals("Garage", cursor.getString(0))
            }
            query(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'print_jobs'",
            ).use { cursor -> assertTrue(cursor.moveToFirst()) }
            close()
        }
    }

    @Test
    fun migrationThreeToFourAddsPhoneLocalPrinterBindings() {
        val databaseName = "pandary-migration-three-to-four"
        helper.createDatabase(databaseName, 3).close()

        helper.runMigrationsAndValidate(
            databaseName,
            4,
            true,
            PandaryDatabase.MIGRATION_3_4,
        ).apply {
            query(
                "SELECT name FROM sqlite_master " +
                    "WHERE type = 'table' AND name = 'printer_bindings'",
            ).use { cursor -> assertTrue(cursor.moveToFirst()) }
            close()
        }
    }

    @Test
    fun migrationFourToFivePreservesQueuedWorkAndAddsConvergenceState() {
        val databaseName = "pandary-migration-four-to-five"
        helper.createDatabase(databaseName, 4).apply {
            execSQL(
                """
                INSERT INTO outbox(
                    id, aggregate_id, operation, created_at, state, attempt_count, last_error
                ) VALUES (
                    'UpsertLocation:garage', 'garage', 'UpsertLocation', 42,
                    'Pending', 2, 'offline'
                )
                """.trimIndent(),
            )
            close()
        }

        helper.runMigrationsAndValidate(
            databaseName,
            5,
            true,
            PandaryDatabase.MIGRATION_4_5,
        ).apply {
            query(
                "SELECT aggregate_id, operation, available_at, attempt_count " +
                    "FROM outbox WHERE id = 'UpsertLocation:garage'",
            ).use { cursor ->
                assertTrue(cursor.moveToFirst())
                assertEquals("garage", cursor.getString(0))
                assertEquals("UpsertLocation", cursor.getString(1))
                assertEquals(42, cursor.getLong(2))
                assertEquals(2, cursor.getInt(3))
            }
            query(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'media_uploads'",
            ).use { cursor -> assertTrue(cursor.moveToFirst()) }
            query(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'synced_nodes'",
            ).use { cursor -> assertTrue(cursor.moveToFirst()) }
            close()
        }
    }

    @Test
    fun migrationFiveToSixAddsWorkspaceScopedProcessingRunState() {
        val databaseName = "pandary-migration-five-to-six"
        helper.createDatabase(databaseName, 5).apply { close() }

        helper.runMigrationsAndValidate(
            databaseName,
            6,
            true,
            PandaryDatabase.MIGRATION_5_6,
        ).apply {
            query(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'processing_runs'",
            ).use { cursor -> assertTrue(cursor.moveToFirst()) }
            query(
                "SELECT name FROM sqlite_master WHERE type = 'index' " +
                    "AND name = 'index_processing_runs_workspace_id_source_operation_id'",
            ).use { cursor -> assertTrue(cursor.moveToFirst()) }
            close()
        }
    }

    @Test
    fun migrationSixToSevenAddsWorkspaceScopedCorrectionState() {
        val databaseName = "pandary-migration-six-to-seven"
        helper.createDatabase(databaseName, 6).apply { close() }

        helper.runMigrationsAndValidate(
            databaseName,
            7,
            true,
            PandaryDatabase.MIGRATION_6_7,
        ).apply {
            query(
                "SELECT name FROM sqlite_master WHERE type = 'table' " +
                    "AND name = 'node_reclassifications'",
            ).use { cursor -> assertTrue(cursor.moveToFirst()) }
            query(
                "SELECT name FROM sqlite_master WHERE type = 'index' " +
                    "AND name = 'index_node_reclassifications_workspace_id_source_operation_id'",
            ).use { cursor -> assertTrue(cursor.moveToFirst()) }
            close()
        }
    }

    @Test
    fun migrationSevenToEightPreservesLabelsAndAllowsCanonicalItemTargets() {
        val databaseName = "pandary-migration-seven-to-eight"
        helper.createDatabase(databaseName, 7).apply {
            execSQL(
                """
                INSERT INTO locations(
                    id, parent_id, parent_scope, name, normalized_name, kind,
                    marker_strategy, short_code, created_at
                ) VALUES (
                    'garage', NULL, '__pandary_root__', 'Garage', 'garage', 'Garage',
                    'PrintLabel', 'PND-00000-00000-0', 1
                )
                """.trimIndent(),
            )
            execSQL(
                """
                INSERT INTO labels(
                    id, node_id, token, human_code, payload, payload_version,
                    template_revision, status, sync_state, created_at, revoked_at
                ) VALUES (
                    'label-1', 'garage', '0198ca25-1111-7000-8000-000000000001',
                    'ABCDE-FGHIJ-0', 'P1:TOKEN', 2, 'standard-v2', 'active',
                    'Synced', 1, NULL
                )
                """.trimIndent(),
            )
            execSQL(
                """
                INSERT INTO print_jobs(
                    id, server_id, label_id, printer_profile_id, client_operation_id,
                    kind, copies, state, document_snapshot_json, template_snapshot_json,
                    media_snapshot_json, profile_snapshot_json, content_sha256, attempt_count,
                    lease_token, lease_expires_at, printed_at, last_error_code, last_error_detail,
                    sync_state, created_at, updated_at
                ) VALUES (
                    'job-1', NULL, 'label-1', NULL, 'operation-1', 'label', 1, 'queued',
                    '{}', '{}', '{}', '{}', 'hash', 1, NULL, NULL, NULL, NULL, NULL,
                    'Pending', 2, 2
                )
                """.trimIndent(),
            )
            execSQL(
                """
                INSERT INTO print_attempts(
                    id, job_id, sequence, state, driver_key, driver_version, started_at,
                    finished_at, bytes_sent, completion_confidence, error_code, error_detail,
                    diagnostics_json
                ) VALUES (
                    'attempt-1', 'job-1', 1, 'failed', 'simulator', '1', 3,
                    4, 0, 'confirmed_not_printed', 'test', NULL, '{}'
                )
                """.trimIndent(),
            )
            close()
        }

        helper.runMigrationsAndValidate(
            databaseName,
            8,
            true,
            PandaryDatabase.MIGRATION_7_8,
        ).apply {
            query("SELECT node_id, human_code FROM labels WHERE id = 'label-1'").use { cursor ->
                assertTrue(cursor.moveToFirst())
                assertEquals("garage", cursor.getString(0))
                assertEquals("ABCDE-FGHIJ-0", cursor.getString(1))
            }
            query("PRAGMA foreign_key_list(labels)").use { cursor ->
                assertTrue(!cursor.moveToFirst())
            }
            execSQL(
                "UPDATE labels SET node_id = 'canonical-item-not-in-locations' WHERE id = 'label-1'",
            )
            query("SELECT label_id FROM print_jobs WHERE id = 'job-1'").use { cursor ->
                assertTrue(cursor.moveToFirst())
                assertEquals("label-1", cursor.getString(0))
            }
            query("SELECT job_id FROM print_attempts WHERE id = 'attempt-1'").use { cursor ->
                assertTrue(cursor.moveToFirst())
                assertEquals("job-1", cursor.getString(0))
            }
            query("PRAGMA foreign_key_check").use { cursor ->
                assertTrue(!cursor.moveToFirst())
            }
            close()
        }
    }

    @Test
    fun migrationEightToNineAddsWorkspaceScopedAttributeDefinitions() {
        val databaseName = "pandary-migration-eight-to-nine"
        helper.createDatabase(databaseName, 8).close()

        helper.runMigrationsAndValidate(
            databaseName,
            9,
            true,
            PandaryDatabase.MIGRATION_8_9,
        ).apply {
            query("PRAGMA table_info(attribute_definitions)").use { cursor ->
                val columns = mutableSetOf<String>()
                while (cursor.moveToNext()) columns += cursor.getString(1)
                assertTrue("workspace_id" in columns)
                assertTrue("stable_key" in columns)
                assertTrue("value_schema_json" in columns)
                assertTrue("applicable_kind_keys_json" in columns)
                assertTrue("mutation_pin_supported" in columns)
            }
            query(
                "SELECT name FROM sqlite_master WHERE type = 'index' " +
                    "AND name = 'index_attribute_definitions_workspace_id_display_priority_display_name'",
            ).use { cursor -> assertTrue(cursor.moveToFirst()) }
            close()
        }
    }

    @Test
    fun migrationNineToTenMarksEveryLegacyCaptureFinalizedWithItsOriginalIntent() {
        val databaseName = "pandary-migration-nine-to-ten"
        helper.createDatabase(databaseName, 9).apply {
            execSQL(
                """
                INSERT INTO captures(
                    id, workspace_id, location_id, mode, title, text_note, photo_path, audio_path,
                    quantity, created_at, updated_at, sync_state, ingestion_batch_id,
                    ingestion_entry_id, client_entry_id, observation_id, server_version, archived_at
                ) VALUES (
                    'legacy-capture', NULL, 'garage', 'Snap', 'Old wrench', NULL,
                    '/captures/wrench.jpg', NULL, NULL, 1, 1, 'Pending', NULL, NULL, NULL,
                    NULL, NULL, NULL
                )
                """.trimIndent(),
            )
            close()
        }

        helper.runMigrationsAndValidate(
            databaseName,
            10,
            true,
            PandaryDatabase.MIGRATION_9_10,
        ).apply {
            query(
                "SELECT persistence_state, processing_timing, processing_intent " +
                    "FROM captures WHERE id = 'legacy-capture'",
            ).use { cursor ->
                assertTrue(cursor.moveToFirst())
                assertEquals("Finalized", cursor.getString(0))
                assertEquals("Now", cursor.getString(1))
                assertEquals("default", cursor.getString(2))
            }
            query(
                "SELECT name FROM sqlite_master WHERE type = 'index' " +
                    "AND name = 'index_captures_workspace_id_persistence_state'",
            ).use { cursor -> assertTrue(cursor.moveToFirst()) }
            close()
        }
    }

    @Test
    fun migrationTenToElevenBackfillsEveryPrintingRowAndSettingIntoTheActiveWorkspace() {
        val databaseName = "pandary-migration-ten-to-eleven-printing"
        val workspaceId = "0198ca25-1111-7000-8000-000000000001"
        helper.createDatabase(databaseName, 10).apply {
            execSQL(
                "INSERT INTO app_settings(`key`, value) VALUES ('active_workspace_id', '$workspaceId')",
            )
            execSQL(
                "INSERT INTO app_settings(`key`, value) VALUES ('printing_device_id', 'device-1')",
            )
            execSQL(
                "INSERT INTO app_settings(`key`, value) VALUES ('printing_local_agent_id', 'agent-1')",
            )
            execSQL(
                "INSERT INTO app_settings(`key`, value) VALUES ('printing_default_profile_id', 'profile-1')",
            )
            execSQL(
                "INSERT INTO app_settings(`key`, value) VALUES ('printing_policy_mode', 'queue')",
            )
            execSQL("INSERT INTO app_settings(`key`, value) VALUES ('printing_policy_copies', '2')")
            execSQL(
                "INSERT INTO app_settings(`key`, value) VALUES ('printing_policy_version', '3')",
            )
            execSQL(
                """INSERT INTO printer_media_profiles VALUES (
                    'media-1', 'stock', 'Stock', 'label', 'rectangle', 40.0, 12.0, 2.0,
                    'none', NULL, NULL, 'Synced', 1
                )
                """.trimIndent(),
            )
            execSQL(
                """INSERT INTO label_template_revisions VALUES (
                    'template-1', 'standard', 2, 'Standard', 'adaptive', '{}', 'active', 'Synced', 1
                )
                """.trimIndent(),
            )
            execSQL(
                """INSERT INTO print_agents VALUES (
                    'agent-1', 'device-1', 'Phone', '1', '[]', '{}', 'online', NULL, 'Synced'
                )
                """.trimIndent(),
            )
            execSQL(
                """INSERT INTO printer_profiles VALUES (
                    'profile-1', 'Printer', 'niimbot_d110', '1', 'media-1', 'stock', 'agent-1',
                    'standard', 2, '{}', 1, 'active', 'untested', NULL, 1, 'Synced', 1, 1
                )
                """.trimIndent(),
            )
            execSQL(
                """INSERT INTO printer_bindings VALUES (
                    'binding-1', 'profile-1', 'ble', 'AA:BB', 'Printer', NULL, 12, 'active',
                    'inspected', NULL, '[]', NULL, NULL, 1, 1
                )
                """.trimIndent(),
            )
            execSQL(
                """INSERT INTO labels VALUES (
                    'label-1', 'node-1', 'token-1', 'CODE-1', 'P1:token', 2, 'standard-v2',
                    'active', 'Synced', 1, NULL
                )
                """.trimIndent(),
            )
            execSQL(
                """INSERT INTO print_jobs VALUES (
                    'job-1', 'server-job-1', 'label-1', 'profile-1', 'operation-1', 'label', 1,
                    'claimed', '{}', '{}', '{}', '{}', 'hash', 1, 'lease', 9, NULL, NULL, NULL,
                    'Pending', 1, 1
                )
                """.trimIndent(),
            )
            execSQL(
                """INSERT INTO print_attempts VALUES (
                    'attempt-1', 'job-1', 1, 'started', 'driver', '1', 1, NULL, 0, 'none', NULL,
                    NULL, '{}'
                )
                """.trimIndent(),
            )
            close()
        }

        helper.runMigrationsAndValidate(
            databaseName,
            11,
            true,
            PandaryDatabase.MIGRATION_10_11,
        ).apply {
            listOf(
                "printer_media_profiles",
                "label_template_revisions",
                "print_agents",
                "printer_profiles",
                "printer_bindings",
                "labels",
                "print_jobs",
                "print_attempts",
            ).forEach { table ->
                query("SELECT workspace_id FROM $table LIMIT 1").use { cursor ->
                    assertTrue("$table was not backfilled", cursor.moveToFirst())
                    assertEquals(workspaceId, cursor.getString(0))
                }
            }
            query(
                "SELECT value FROM app_settings WHERE `key` = " +
                    "'printing/$workspaceId/printing_local_agent_id'",
            ).use { cursor ->
                assertTrue(cursor.moveToFirst())
                assertEquals("agent-1", cursor.getString(0))
            }
            query(
                "SELECT COUNT(*) FROM app_settings WHERE `key` = 'printing_default_profile_id'",
            ).use { cursor ->
                assertTrue(cursor.moveToFirst())
                assertEquals(0, cursor.getInt(0))
            }
            query(
                "SELECT value FROM app_settings WHERE `key` = 'printing_device_id'",
            ).use { cursor ->
                assertTrue(cursor.moveToFirst())
                assertEquals("device-1", cursor.getString(0))
            }
            query("PRAGMA foreign_key_check").use { cursor -> assertTrue(!cursor.moveToFirst()) }
            close()
        }
    }

    @Test
    fun migrationTenToElevenQuarantinesPrintingWhenNoActiveWorkspaceExists() {
        val databaseName = "pandary-migration-ten-to-eleven-printing-quarantine"
        helper.createDatabase(databaseName, 10).apply {
            execSQL(
                """INSERT INTO print_jobs VALUES (
                    'job-1', NULL, NULL, NULL, 'operation-1', 'test', 1, 'waiting_for_printer',
                    '{}', '{}', '{}', '{}', 'hash', 0, NULL, NULL, NULL, NULL, NULL, 'Pending', 1, 1
                )
                """.trimIndent(),
            )
            close()
        }

        helper.runMigrationsAndValidate(
            databaseName,
            11,
            true,
            PandaryDatabase.MIGRATION_10_11,
        ).apply {
            query("SELECT workspace_id FROM print_jobs WHERE id = 'job-1'").use { cursor ->
                assertTrue(cursor.moveToFirst())
                assertEquals("__pandary_quarantined_legacy_printing__", cursor.getString(0))
            }
            query("PRAGMA foreign_key_check").use { cursor -> assertTrue(!cursor.moveToFirst()) }
            close()
        }
    }

    @Test
    fun migrationElevenToTwelveMakesLegacyMissingMarkersHonestAndScopesNodeKeys() {
        val databaseName = "pandary-migration-eleven-to-twelve-tombstones"
        helper.createDatabase(databaseName, 11).apply {
            execSQL(
                """
                INSERT INTO synced_nodes(
                    id, workspace_id, parent_id, kind_key, title, record_state, version,
                    representative_media_id, detail_json, archived_at, deleted_at, updated_at
                ) VALUES (
                    '0198ca25-1111-7000-8000-000000000010',
                    '0198ca25-1111-7000-8000-000000000001',
                    'parent', 'item', 'Old private title', 'deleted', 7, 'media',
                    '{"private":"detail"}', NULL, 123, 456
                )
                """.trimIndent(),
            )
            close()
        }

        helper.runMigrationsAndValidate(
            databaseName,
            12,
            true,
            PandaryDatabase.MIGRATION_11_12,
        ).apply {
            query(
                "SELECT record_state, deleted_at, parent_id, title, detail_json, tombstone_id, " +
                    "tombstone_deletion_version, tombstone_purge_after FROM synced_nodes",
            ).use { cursor ->
                assertTrue(cursor.moveToFirst())
                assertEquals("missing", cursor.getString(0))
                assertTrue(cursor.isNull(1))
                assertTrue(cursor.isNull(2))
                assertTrue(cursor.isNull(3))
                assertEquals("{}", cursor.getString(4))
                assertTrue(cursor.isNull(5))
                assertTrue(cursor.isNull(6))
                assertTrue(cursor.isNull(7))
            }
            query("PRAGMA table_info(synced_nodes)").use { cursor ->
                val primaryKeyColumns = mutableListOf<Pair<Int, String>>()
                while (cursor.moveToNext()) {
                    val primaryKeyPosition = cursor.getInt(5)
                    if (primaryKeyPosition > 0) {
                        primaryKeyColumns += primaryKeyPosition to cursor.getString(1)
                    }
                }
                assertEquals(
                    listOf("workspace_id", "id"),
                    primaryKeyColumns.sortedBy { it.first }.map { it.second },
                )
            }
            close()
        }
    }

    @Test
    fun migrationThirteenToFourteenAddsIndependentCollectionIntentTables() {
        val databaseName = "pandary-migration-thirteen-to-fourteen-collections"
        helper.createDatabase(databaseName, 13).close()

        helper.runMigrationsAndValidate(
            databaseName,
            14,
            true,
            PandaryDatabase.MIGRATION_13_14,
        ).apply {
            query("SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'collections'")
                .use { cursor -> assertTrue(cursor.moveToFirst()) }
            query(
                "SELECT name FROM sqlite_master WHERE type = 'table' " +
                    "AND name = 'node_collection_memberships'",
            ).use { cursor -> assertTrue(cursor.moveToFirst()) }
            query(
                "SELECT name FROM sqlite_master WHERE type = 'table' " +
                    "AND name = 'node_collection_intents'",
            ).use { cursor -> assertTrue(cursor.moveToFirst()) }
            query(
                "SELECT collection_membership_version FROM synced_nodes LIMIT 1",
            ).use { cursor -> assertTrue(!cursor.moveToFirst()) }
            close()
        }
    }

    @Test
    fun migrationFourteenToFifteenRetainsCaptureRowsWithNullSupplementDefaults() {
        val databaseName = "pandary-migration-fourteen-to-fifteen-supplement"
        helper.createDatabase(databaseName, 14).apply {
            execSQL(
                "INSERT INTO captures(id, location_id, mode, title, text_note, " +
                    "photo_path, audio_path, " +
                    "quantity, created_at, updated_at, sync_state) " +
                    "VALUES('retained', 'location', 'Write', 'Original', 'raw note', " +
                    "NULL, NULL, NULL, 1, 2, 'Pending')",
            )
            close()
        }
        helper.runMigrationsAndValidate(
            databaseName,
            15,
            true,
            PandaryDatabase.MIGRATION_14_15,
        ).apply {
            query(
                "SELECT title, text_note, target_node_id, target_node_title, " +
                    "target_authority_key FROM captures WHERE id = 'retained'",
            ).use { cursor ->
                assertTrue(cursor.moveToFirst())
                assertEquals("Original", cursor.getString(0))
                assertEquals("raw note", cursor.getString(1))
                assertTrue(cursor.isNull(2) && cursor.isNull(3) && cursor.isNull(4))
            }
            close()
        }
    }

    @Test
    fun migrationFifteenToSixteenAddsScopedCategoryCacheWithoutTouchingCaptures() {
        val databaseName = "pandary-migration-fifteen-to-sixteen-category-cache"
        helper.createDatabase(databaseName, 15).apply {
            execSQL(
                "INSERT INTO captures(id, location_id, mode, title, text_note, " +
                    "photo_path, audio_path, quantity, created_at, updated_at, sync_state) " +
                    "VALUES('retained', 'location', 'Write', 'Original', 'raw note', " +
                    "NULL, NULL, NULL, 1, 2, 'Pending')",
            )
            execSQL(
                "INSERT INTO app_settings(`key`, value) " +
                    "VALUES('active_workspace_id', 'workspace-a')",
            )
            close()
        }

        helper.runMigrationsAndValidate(
            databaseName,
            16,
            true,
            PandaryDatabase.MIGRATION_15_16,
        ).apply {
            query(
                "SELECT title, text_note FROM captures WHERE id = 'retained'",
            ).use { cursor ->
                assertTrue(cursor.moveToFirst())
                assertEquals("Original", cursor.getString(0))
                assertEquals("raw note", cursor.getString(1))
            }
            query(
                "SELECT value FROM app_settings WHERE `key` = 'active_workspace_id'",
            ).use { cursor ->
                assertTrue(cursor.moveToFirst())
                assertEquals("workspace-a", cursor.getString(0))
            }
            query(
                "SELECT name FROM sqlite_master " +
                    "WHERE type = 'table' AND name = 'category_cache'",
            ).use { cursor -> assertTrue(cursor.moveToFirst()) }
            query(
                "SELECT name FROM sqlite_master WHERE type = 'index' " +
                    "AND name = 'index_category_cache_authority_key_workspace_id_sort_order'",
            ).use { cursor -> assertTrue(cursor.moveToFirst()) }
            query("PRAGMA foreign_key_check").use { cursor ->
                assertTrue(!cursor.moveToFirst())
            }
            close()
        }
    }
}
