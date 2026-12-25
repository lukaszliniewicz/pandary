package io.github.lukaszliniewicz.pandary.ui

import android.Manifest
import android.os.SystemClock
import androidx.activity.ComponentActivity
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.junit4.v2.createAndroidComposeRule
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTextInput
import androidx.test.platform.app.InstrumentationRegistry
import io.github.lukaszliniewicz.pandary.domain.CaptureDraft
import io.github.lukaszliniewicz.pandary.domain.CaptureMode
import io.github.lukaszliniewicz.pandary.domain.CapturePersistenceState
import io.github.lukaszliniewicz.pandary.domain.CaptureRecord
import io.github.lukaszliniewicz.pandary.domain.LocationKind
import io.github.lukaszliniewicz.pandary.domain.LocationNode
import io.github.lukaszliniewicz.pandary.domain.MarkerStrategy
import io.github.lukaszliniewicz.pandary.domain.SyncState
import io.github.lukaszliniewicz.pandary.ui.screens.CaptureScreen
import io.github.lukaszliniewicz.pandary.ui.screens.SupplementCaptureContext
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryTheme
import java.io.File
import java.util.UUID
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test

/** Exercises real capture controls; persistence callbacks make save failures deterministic. */
class SupplementCaptureTest {
    @get:Rule val compose = createAndroidComposeRule<ComponentActivity>()
    private var draft by mutableStateOf<CaptureRecord?>(null)
    private var destination by mutableStateOf(context("lantern", "Field lantern"))
    private val saved = mutableListOf<CaptureRecord>()
    private val targets = mutableMapOf<String, CaptureTarget>()
    private var failSave = false
    private var closed = 0
    private var hasUnsavedInput = false

    @Before
    fun keepWindowAwake() {
        keepAuditActivityAwake()
    }

    @Test
    fun failedSaveKeepsThePinnedNoteAndOnlySuccessfulSaveAdvances() {
        destination = destination.copy(nextTitle = "Brass clock", total = 2)
        render { record, advance ->
            assertEquals(true, advance)
            saved += record
            destination = context("clock", "Brass clock").copy(autoStart = false, position = 2)
        }
        addNote("Bought at the flea market for 25 euros")
        compose.onNodeWithTag("supplement-session-title").assertIsDisplayed()
        saveVisualEvidence("supplement-note-ready", compose.onNodeWithTag("capture-session"))
        failSave = true
        compose.onNodeWithContentDescription("Save and start next item").performClick()
        compose.runOnIdle {
            assertEquals(0, saved.size)
            assertEquals("lantern", draft?.targetNodeId)
            assertEquals("Bought at the flea market for 25 euros", draft?.textNote)
        }
        compose.onNodeWithText("Adding to Field lantern").assertIsDisplayed()
        failSave = false
        compose.onNodeWithContentDescription("Save and start next item").performClick()
        compose.onNodeWithText("Adding to Brass clock").assertIsDisplayed()
        compose.onNodeWithContentDescription("Stop recording").assertDoesNotExist()
        compose.onNodeWithContentDescription("Save evidence and return to catalogue").assertExists()
        compose.runOnIdle {
            assertEquals("lantern", saved.single().targetNodeId)
            assertEquals("authority-a", saved.single().targetAuthorityKey)
            assertNull(draft)
        }
        compose.onNodeWithContentDescription("Add text note").performClick()
        addNote("Clock is missing its winding key")
        compose.onNodeWithContentDescription(
            "Save evidence and return to catalogue",
        ).assertIsEnabled()
        compose.onNodeWithContentDescription("Save evidence and return to catalogue").performClick()
        compose.runOnIdle {
            assertEquals(listOf("lantern", "clock"), saved.map { it.targetNodeId })
        }
    }

    @Test
    fun anOpenNoteIsUnsavedInputUntilItIsStored() {
        render { record, _ -> saved += record }
        compose.onNodeWithText("Note for ${destination.title}").assertIsDisplayed()
        compose.runOnIdle { assertTrue(hasUnsavedInput) }
        addNote("Smells of lamp oil")
        compose.runOnIdle {
            assertEquals("Smells of lamp oil", draft?.textNote)
            assertFalse(hasUnsavedInput)
        }
    }

    @Test
    fun closeKeepsSupplementDraftAndReturnsWithoutEnqueuing() {
        render { record, _ -> saved += record }
        addNote("Check the small crack on the base")
        compose.onNodeWithContentDescription("Close capture session").performClick()
        compose.onNodeWithText("Keep draft & close").performClick()
        compose.runOnIdle {
            assertEquals(1, closed)
            assertEquals(0, saved.size)
            assertEquals("lantern", draft?.targetNodeId)
            assertEquals(CapturePersistenceState.Draft, draft?.persistenceState)
        }
    }

    @Test
    fun photoQuickActionSavesAnOriginalForTheSelectedRecord() {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        // Real camera and microphone: only the disposable audit package runs these.
        assumeTrue(instrumentation.targetContext.packageName.endsWith(".audit"))
        instrumentation.uiAutomation.grantRuntimePermission(
            instrumentation.targetContext.packageName,
            Manifest.permission.CAMERA,
        )
        destination = destination.copy(initialMode = CaptureMode.Snap)
        render { record, _ -> saved += record }
        compose.onNodeWithText("Adding to Field lantern").assertIsDisplayed()
        compose.onNodeWithTag("camera-preview-bounds").assertIsDisplayed()
        SystemClock.sleep(1_500) // Bounded CameraX warm-up, then wait for actual persistence.
        compose.onNodeWithContentDescription("Add photo").performClick()
        compose.waitUntil(15_000) { draft?.photoPaths?.size == 1 }
        compose.runOnIdle {
            assertEquals("lantern", draft?.targetNodeId)
            assertTrue(File(requireNotNull(draft).photoPaths.single()).length() > 0)
        }
        saveVisualEvidence("supplement-photo-ready", compose.onNodeWithTag("capture-session"))
        compose.onNodeWithContentDescription("Save evidence and return to catalogue").performClick()
        compose.runOnIdle {
            assertEquals("lantern", saved.single().targetNodeId)
            assertEquals(1, saved.single().photoPaths.size)
        }
    }

    @Test
    fun voiceQuickActionRecordsForTheSelectedRecordAndRetainsItsAudio() {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        // Real camera and microphone: only the disposable audit package runs these.
        assumeTrue(instrumentation.targetContext.packageName.endsWith(".audit"))
        instrumentation.uiAutomation.grantRuntimePermission(
            instrumentation.targetContext.packageName,
            Manifest.permission.RECORD_AUDIO,
        )
        destination = destination.copy(initialMode = CaptureMode.Speak)
        render { record, _ -> saved += record }
        compose.onNodeWithText("Adding to Field lantern").assertIsDisplayed()
        compose.onNodeWithContentDescription("Stop recording").assertIsDisplayed()
        SystemClock.sleep(1_200) // Real MediaRecorder needs some samples before stop.
        compose.onNodeWithContentDescription("Stop recording").performClick()
        compose.waitUntil(10_000) { draft?.audioPath != null }
        compose.onNodeWithContentDescription("Save evidence and return to catalogue").performClick()
        compose.runOnIdle {
            assertEquals("lantern", saved.single().targetNodeId)
            assertEquals("authority-a", saved.single().targetAuthorityKey)
            assertTrue(File(requireNotNull(saved.single().audioPath)).length() > 0)
        }
    }

    @Test
    fun photoFromANoteOpensPreviewBeforeTakingAPicture() {
        render { record, _ -> saved += record }
        compose.onNodeWithTag("draft-note-dialog").assertIsDisplayed()
        compose.onNodeWithText("+ Photo").performClick()
        // The first click switches into camera mode and must not capture without a preview.
        compose.onNodeWithTag("draft-note-dialog").assertDoesNotExist()
        compose.runOnIdle {
            assertEquals("lantern", draft?.targetNodeId)
            assertEquals(emptyList<String>(), draft?.photoPaths)
        }
        assertTrue(
            compose.onAllNodesWithTag("camera-preview-bounds").fetchSemanticsNodes().isNotEmpty() ||
                compose.onAllNodesWithText("Allow camera").fetchSemanticsNodes().isNotEmpty(),
        )
    }

    private fun addNote(note: String) {
        compose.onNodeWithText("Note for ${destination.title}").assertIsDisplayed()
        compose.onNodeWithTag("draft-note-field").performTextInput(note)
        compose.onNodeWithText("Add note").performClick()
        compose.waitForIdle()
    }

    private fun render(onSaved: (CaptureRecord, Boolean) -> Unit) {
        compose.setContent {
            PandaryTheme {
                key(destination.nodeId) {
                    CaptureScreen(
                        locations = listOf(root()),
                        currentLocation = null,
                        lastCapture = null,
                        activeDraft = draft,
                        queueCount = 0,
                        allocateCaptureTarget = ::allocateTarget,
                        captureTargetFor = { targets.getValue(it) },
                        onSelectLocation = {},
                        onCreateLocation = { _, _, _ ->
                            error("An addition must not create a place")
                        },
                        onPersistDraft = { submitted, done ->
                            val record = submitted.toRecord()
                            draft = record
                            done(Result.success(record))
                        },
                        onFinalizeDraft = { _, done ->
                            if (failSave) {
                                done(Result.failure(IllegalStateException("Storage unavailable")))
                            } else {
                                val record = requireNotNull(draft).copy(
                                    persistenceState = CapturePersistenceState.Finalized,
                                )
                                draft = null
                                done(Result.success(record))
                            }
                        },
                        onDiscardDraft = { _, done ->
                            draft = null
                            done(Result.success(Unit))
                        },
                        onOpenQueue = {},
                        onMessage = {},
                        supplement = destination,
                        onSupplementSaved = onSaved,
                        onSupplementClosed = { closed += 1 },
                        onUnsavedInput = { hasUnsavedInput = it },
                    )
                }
            }
        }
    }

    private fun allocateTarget(): CaptureTarget {
        val id = UUID.randomUUID().toString()
        val directory = File(compose.activity.cacheDir, "supplement-test/$id").apply { mkdirs() }
        return CaptureTarget(
            id,
            File(directory, "$id.jpg"),
            File(directory, "$id.m4a"),
            File(directory, "$id.ready"),
        ).also { targets[id] = it }
    }

    private fun CaptureDraft.toRecord() = CaptureRecord(
        id, locationId, "Home", mode, "Add to $targetNodeTitle", textNote, photoPaths,
        audioPath, quantity, 1L, SyncState.Pending,
        persistenceState = CapturePersistenceState.Draft,
        processingTiming = processingTiming,
        targetNodeId = targetNodeId,
        targetNodeTitle = targetNodeTitle,
        targetAuthorityKey = targetAuthorityKey,
    )

    private fun context(id: String, title: String) = SupplementCaptureContext(
        id,
        title,
        "workspace-a",
        "authority-a",
        CaptureMode.Write,
        autoStart = true,
    )

    private fun root() = LocationNode(
        "home", null, "Home", LocationKind.Room, MarkerStrategy.MarkLater,
        "HOME", 0L, "Home", 0, 0,
    )
}
