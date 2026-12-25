package io.github.lukaszliniewicz.pandary.data

import androidx.room.testing.MigrationTestHelper
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import io.github.lukaszliniewicz.pandary.data.local.PandaryDatabase
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class CaptureRecoveryMigrationTest {
    @get:Rule
    val helper = MigrationTestHelper(
        InstrumentationRegistry.getInstrumentation(),
        PandaryDatabase::class.java,
    )

    @Test
    fun migrationTwelveToThirteenAddsRecoveryTablesWithoutChangingLegacyRows() {
        val databaseName = "pandary-migration-twelve-to-thirteen-recovery"
        helper.createDatabase(databaseName, 12).apply {
            execSQL(
                """
                INSERT INTO captures(
                    id, location_id, mode, title, text_note, photo_path, audio_path,
                    created_at, updated_at, sync_state, persistence_state, processing_timing,
                    processing_intent
                ) VALUES (
                    'legacy-capture', 'legacy-location', 'Write', 'Legacy note', 'keep',
                    NULL, NULL, 1, 1, 'Pending', 'Finalized', 'Now', 'default'
                )
                """.trimIndent(),
            )
            execSQL(
                """
                INSERT INTO outbox(
                    id, workspace_id, aggregate_type, aggregate_id, operation,
                    schema_version, payload_json, created_at, available_at, state,
                    attempt_count
                ) VALUES (
                    'legacy-outbox', 'legacy-workspace', 'capture', 'legacy-capture',
                    'CreateObservation', 1, '{}', 1, 1, 'Pending', 0
                )
                """.trimIndent(),
            )
            close()
        }

        helper.runMigrationsAndValidate(
            databaseName,
            13,
            true,
            PandaryDatabase.MIGRATION_12_13,
        ).apply {
            query("SELECT title FROM captures WHERE id = 'legacy-capture'").use { cursor ->
                assertTrue(cursor.moveToFirst())
                assertEquals("Legacy note", cursor.getString(0))
            }
            query("SELECT COUNT(*) FROM outbox WHERE id = 'legacy-outbox'").use { cursor ->
                assertTrue(cursor.moveToFirst())
                assertEquals(1, cursor.getInt(0))
            }
            query(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND " +
                    "name IN ('capture_recovery_plans', 'capture_recovery_media') " +
                    "ORDER BY name",
            ).use { cursor ->
                val tables = buildList {
                    while (cursor.moveToNext()) add(cursor.getString(0))
                }
                assertEquals(listOf("capture_recovery_media", "capture_recovery_plans"), tables)
            }
            query("PRAGMA foreign_key_check").use { cursor -> assertTrue(!cursor.moveToFirst()) }
            close()
        }
    }
}
