package io.github.lukaszliniewicz.pandary.ui

import android.Manifest
import android.os.SystemClock
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertTextContains
import androidx.compose.ui.test.hasAnyAncestor
import androidx.compose.ui.test.hasClickAction
import androidx.compose.ui.test.hasTestTag
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.isDialog
import androidx.compose.ui.test.junit4.v2.createAndroidComposeRule
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollToIndex
import androidx.compose.ui.test.performScrollToNode
import androidx.compose.ui.test.performSemanticsAction
import androidx.compose.ui.test.performTextInput
import androidx.lifecycle.ViewModelProvider
import androidx.test.platform.app.InstrumentationRegistry
import io.github.lukaszliniewicz.pandary.MainActivity
import io.github.lukaszliniewicz.pandary.domain.CaptureProcessingTiming
import io.github.lukaszliniewicz.pandary.domain.CaptureRecord
import java.io.File
import java.security.MessageDigest
import java.util.concurrent.atomic.AtomicBoolean
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test

/** Actual camera, recorder, persistence and navigation; only the disposable audit app. */
class CaptureWorkflowTest {
    @get:Rule val compose = createAndroidComposeRule<MainActivity>()
    private lateinit var viewModel: PandaryViewModel

    @Before
    fun prepareDisposableApp() {
        assumeTrue(compose.activity.packageName.endsWith(".audit"))
        listOf(Manifest.permission.CAMERA, Manifest.permission.RECORD_AUDIO).forEach {
            InstrumentationRegistry.getInstrumentation().uiAutomation
                .grantRuntimePermission(compose.activity.packageName, it)
        }
        compose.runOnUiThread {
            viewModel = ViewModelProvider(compose.activity)[PandaryViewModel::class.java]
        }
        keepAuditActivityAwake()
        compose.waitUntil(10_000) { viewModel.snapshot.value.currentLocationId != null }
        // Only this explicitly disposable package is reset after an interrupted check.
        viewModel.snapshot.value.activeCaptureDraft?.let { previous ->
            val discarded = AtomicBoolean(false)
            compose.runOnUiThread {
                viewModel.discardCaptureDraft(previous.id) { result ->
                    check(result.isSuccess)
                    discarded.set(true)
                }
            }
            compose.waitUntil(10_000) {
                discarded.get() && viewModel.snapshot.value.activeCaptureDraft == null
            }
        }
        compose.waitForIdle()
    }

    @Test
    fun photoSaveAppearsInFindEvenWhenItsMatchingSearchPredatesCapture() {
        compose.onNode(hasText("Find") and hasClickAction()).performClick()
        compose.waitUntil(10_000) {
            viewModel.catalogueSearch.value.active &&
                !viewModel.catalogueSearch.value.loading
        }
        val searchBefore = viewModel.catalogueSearch.value
        compose.onNode(hasText("Capture") and hasClickAction()).performClick()
        openCamera()
        takePhoto()
        val draft = awaitDraft(1)
        compose.onNodeWithTag("capture-draft-evidence").assertIsDisplayed()
        compose.onNodeWithContentDescription("Save and start next item").performClick()
        val saved = awaitFinalized(draft.id)
        assertEquals(1, saved.photoPaths.size)
        assertTrue(File(saved.photoPaths.single()).length() > 0)
        compose.onNodeWithContentDescription("Close capture session").performClick()
        compose.onNode(hasText("Find") and hasClickAction()).performClick()
        compose.onNodeWithTag(
            "catalogue-results",
        ).performScrollToNode(hasTestTag("catalogue-entry-${saved.id}"))
        compose.onNodeWithTag("catalogue-entry-${saved.id}").assertIsDisplayed()
        // The old ranked search is preserved, while the current local corpus adds this row.
        assertEquals(
            searchBefore.entries.map {
                it.id
            },
            viewModel.catalogueSearch.value.entries.map { it.id },
        )
        saveVisualEvidence("capture-saved-find", compose.onNodeWithTag("catalogue-results"))
        openSavedPhoto(saved, name = "Not named yet")
        saveVisualEvidence("capture-saved-detail", compose.onNodeWithTag("catalogue-detail-list"))
        compose.onNodeWithTag("catalogue-local-evidence-open-0").performClick()
        awaitLightboxImage()
        saveVisualEvidence(
            "capture-saved-lightbox",
            compose.onNodeWithTag("catalogue-evidence-lightbox"),
        )
        compose.onNodeWithTag("catalogue-evidence-lightbox-close").performClick()
    }

    @Test
    fun removeThenAddPhotoAndQuickVoiceSavesAllRemainingEvidenceAsOneItem() {
        openCamera()
        takePhoto()
        val first = awaitDraft(1)
        takePhoto()
        val twoPhotos = awaitDraft(2)
        val retained = twoPhotos.photoPaths.last()
        val retainedHash = hash(File(retained))
        compose.onNodeWithContentDescription("Add text note").performClick()
        compose.onNodeWithTag("draft-note-field").performTextInput("Audit capture evidence")
        compose.onNodeWithText("Add note").performClick()
        compose.waitUntil(10_000) {
            viewModel.snapshot.value.activeCaptureDraft?.textNote ==
                "Audit capture evidence"
        }
        saveVisualEvidence("capture-evidence-summary", compose.onNodeWithTag("capture-session"))
        compose.onNodeWithTag("capture-draft-evidence").performClick()
        saveVisualEvidence(
            "capture-evidence-review",
            compose.onNodeWithTag("capture-evidence-review"),
        )
        compose.onNodeWithContentDescription("Remove Photo 1").performClick()
        compose.waitUntil(10_000) {
            viewModel.snapshot.value.activeCaptureDraft?.photoPaths ==
                listOf(retained)
        }
        compose.onNodeWithText("Done").performClick()
        compose.waitUntil(10_000) { !File(first.photoPaths.single()).exists() }
        compose.onNodeWithTag("quick-photo-voice-toggle").performClick()
        saveVisualEvidence("capture-quick-toggle", compose.onNodeWithTag("capture-session"))
        takePhoto()
        compose.waitUntil(10_000) {
            compose.onAllNodes(androidx.compose.ui.test.hasContentDescription("Stop and save item"))
                .fetchSemanticsNodes().isNotEmpty()
        }
        SystemClock.sleep(1_500) // Give the real MediaRecorder a non-empty recording on hardware.
        compose.onNodeWithContentDescription("Stop and save item").performClick()
        val saved = awaitFinalized(first.id)
        assertEquals(2, saved.photoPaths.size)
        assertEquals(retained, saved.photoPaths.first())
        assertEquals(retainedHash, hash(File(retained)))
        assertEquals("Audit capture evidence", saved.textNote)
        assertNotNull(saved.audioPath)
        assertTrue(File(checkNotNull(saved.audioPath)).length() > 0)
        compose.onNodeWithTag("capture-draft-evidence").assertDoesNotExist()
        saveVisualEvidence("capture-quick-next", compose.onNodeWithTag("capture-session"))
        compose.onNodeWithContentDescription("Close capture session").performClick()
        compose.onNode(hasText("Find") and hasClickAction()).performClick()
        openSavedPhoto(saved, name = "Audit capture evidence")
        compose.onNodeWithTag("catalogue-gallery").performScrollToIndex(1)
        compose.onNodeWithTag("catalogue-local-evidence-open-1").performClick()
        awaitLightboxImage()
        compose.onNodeWithText("2 / 2").assertIsDisplayed()
        compose.onNodeWithTag("catalogue-evidence-lightbox-previous").performClick()
        awaitLightboxImage()
        compose.onNodeWithText("1 / 2").assertIsDisplayed()
        compose.onNodeWithTag("catalogue-evidence-lightbox-close").performClick()
    }

    @Test
    fun aRequestEndsWithItsItemWhetherThatIsSavedOrDiscarded() {
        openCamera()
        val asked = askForSomething()
        saveVisualEvidence("capture-request", compose.onNodeWithTag("capture-session"))
        compose.onNodeWithContentDescription("Save and start next item").performClick()
        assertEquals(CaptureProcessingTiming.Request, awaitFinalized(asked.id).processingTiming)

        val dropped = askForSomething()
        compose.onNodeWithContentDescription("Discard active draft").performClick()
        compose.onNode(
            hasText("Discard") and hasClickAction() and hasAnyAncestor(isDialog()),
        ).performClick()
        compose.waitUntil(10_000) { viewModel.snapshot.value.activeCaptureDraft == null }
        assertTrue(viewModel.snapshot.value.captures.none { it.id == dropped.id })
        openCamera()
        takePhoto()
        assertEquals(CaptureProcessingTiming.Now, awaitDraft(1).processingTiming)
    }

    /** A photo starts as an ordinary item, and what is said about it makes it a request. */
    private fun askForSomething(): CaptureRecord {
        takePhoto()
        assertEquals(CaptureProcessingTiming.Now, awaitDraft(1).processingTiming)
        compose.onNodeWithContentDescription("Add text note").performClick()
        compose.onNodeWithTag("draft-note-field").performTextInput("Put this in the attic")
        compose.onNodeWithText("Add note").performClick()
        compose.waitUntil(10_000) {
            compose.onAllNodesWithTag("capture-request").fetchSemanticsNodes().isNotEmpty()
        }
        compose.onNodeWithTag("capture-request").performClick()
        compose.waitUntil(10_000) {
            viewModel.snapshot.value.activeCaptureDraft?.processingTiming ==
                CaptureProcessingTiming.Request
        }
        return checkNotNull(viewModel.snapshot.value.activeCaptureDraft)
    }

    @Test
    fun cancellingQuickRecordingKeepsThePhotoDraftWithoutAutoSaving() {
        openCamera()
        compose.onNodeWithTag("quick-photo-voice-toggle").performClick()
        takePhoto()
        val draft = awaitDraft(1)
        compose.waitUntil(10_000) {
            compose.onAllNodes(androidx.compose.ui.test.hasContentDescription("Stop and save item"))
                .fetchSemanticsNodes().isNotEmpty()
        }
        compose.onNodeWithContentDescription("Close capture session").performClick()
        compose.onNodeWithText("Cancel recording").performClick()
        compose.onNodeWithText("Keep draft & close").performClick()
        compose.runOnIdle {
            val retained = checkNotNull(viewModel.snapshot.value.activeCaptureDraft)
            assertEquals(draft.id, retained.id)
            assertEquals(draft.photoPaths, retained.photoPaths)
            assertEquals(null, retained.audioPath)
            assertTrue(viewModel.snapshot.value.captures.none { it.id == draft.id })
        }
        compose.onNodeWithTag("capture-home-draft-evidence").assertIsDisplayed()
        openCamera()
        compose.onNodeWithContentDescription("Save and start next item").performClick()
        val saved = awaitFinalized(draft.id)
        assertEquals(draft.photoPaths, saved.photoPaths)
        assertEquals(null, saved.audioPath)
    }

    private fun openCamera() {
        compose.onNodeWithTag("start-camera-capture").performClick()
        compose.onNodeWithContentDescription("Add photo").assertIsDisplayed()
        // A press before the camera has started only says so, and the first start is slow.
        SystemClock.sleep(4_000)
    }

    private fun openSavedPhoto(saved: CaptureRecord, name: String) {
        compose.onNodeWithTag("catalogue-results")
            .performScrollToNode(hasTestTag("catalogue-entry-${saved.id}"))
        compose.waitUntil(10_000) {
            compose.onAllNodesWithTag("catalogue-thumbnail-${saved.id}", useUnmergedTree = true)
                .fetchSemanticsNodes().isNotEmpty()
        }
        compose.onNodeWithTag("catalogue-thumbnail-${saved.id}", useUnmergedTree = true)
            .assertIsDisplayed()
        // Invoke this record's exact action, then await the composed detail destination.
        compose.onNodeWithTag("catalogue-entry-${saved.id}")
            .performSemanticsAction(SemanticsActions.OnClick) { it() }
        compose.waitUntil(10_000) {
            compose.onAllNodesWithTag("catalogue-detail-list").fetchSemanticsNodes().isNotEmpty()
        }
        compose.onNodeWithTag("catalogue-detail-name").assertTextContains(name)
        compose.onNodeWithText("ITEM").assertDoesNotExist()
        compose.onNodeWithText("This record has no description yet.").assertDoesNotExist()
        compose.waitUntil(10_000) {
            compose.onAllNodesWithTag("catalogue-local-evidence-open-0")
                .fetchSemanticsNodes().isNotEmpty()
        }
        compose.onNodeWithTag("catalogue-local-evidence-open-0").assertIsDisplayed()
    }

    private fun awaitLightboxImage() {
        compose.waitUntil(10_000) {
            compose.onAllNodesWithTag("catalogue-evidence-lightbox-image")
                .fetchSemanticsNodes().isNotEmpty()
        }
        compose.onNodeWithTag("catalogue-evidence-lightbox-image").assertIsDisplayed()
    }

    private fun takePhoto() {
        compose.onNodeWithContentDescription("Add photo").performClick()
    }

    private fun awaitDraft(photos: Int): CaptureRecord {
        compose.waitUntil(15_000) {
            viewModel.snapshot.value.activeCaptureDraft?.photoPaths?.size ==
                photos
        }
        compose.waitForIdle()
        return checkNotNull(viewModel.snapshot.value.activeCaptureDraft)
    }

    private fun awaitFinalized(id: String): CaptureRecord {
        compose.waitUntil(15_000) { viewModel.snapshot.value.captures.any { it.id == id } }
        compose.waitForIdle()
        assertEquals(null, viewModel.snapshot.value.activeCaptureDraft)
        return viewModel.snapshot.value.captures.single { it.id == id }
    }

    private fun hash(file: File): String = MessageDigest.getInstance("SHA-256")
        .digest(file.readBytes()).joinToString("") { "%02x".format(it) }
}
