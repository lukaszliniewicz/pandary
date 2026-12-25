package io.github.lukaszliniewicz.pandary.ui

import android.content.pm.ActivityInfo
import android.content.res.Configuration
import androidx.activity.ComponentActivity
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.requiredHeight
import androidx.compose.foundation.layout.requiredWidth
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.material3.Text
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.assert
import androidx.compose.ui.test.assertHasNoClickAction
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.assertIsOff
import androidx.compose.ui.test.assertIsOn
import androidx.compose.ui.test.junit4.v2.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.domain.CaptureMode
import io.github.lukaszliniewicz.pandary.domain.CapturePersistenceState
import io.github.lukaszliniewicz.pandary.domain.CaptureProcessingTiming
import io.github.lukaszliniewicz.pandary.domain.CaptureRecord
import io.github.lukaszliniewicz.pandary.domain.SyncState
import io.github.lukaszliniewicz.pandary.media.CameraOutputRatio
import io.github.lukaszliniewicz.pandary.media.CameraTorchState
import io.github.lukaszliniewicz.pandary.ui.screens.CaptureDraftCloseDialog
import io.github.lukaszliniewicz.pandary.ui.screens.CaptureDraftEvidenceDialog
import io.github.lukaszliniewicz.pandary.ui.screens.CaptureHomeContent
import io.github.lukaszliniewicz.pandary.ui.screens.DraftEvidenceRemoval
import io.github.lukaszliniewicz.pandary.ui.screens.DraftNoteDialog
import io.github.lukaszliniewicz.pandary.ui.screens.FullScreenCaptureSession
import io.github.lukaszliniewicz.pandary.ui.screens.LandscapeLiveCameraLayout
import io.github.lukaszliniewicz.pandary.ui.screens.StartCapturingCard
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryTheme
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test

class CameraFirstCaptureSessionTest {
    @Before
    fun keepDisposableWindowAwake() {
        keepAuditActivityAwake()
    }

    @get:Rule
    val compose = createAndroidComposeRule<ComponentActivity>()

    @Test
    fun supplementalLandscapeShowsTheTargetAndNamedSaveActionAtLargeTextSize() {
        val originalOrientation = compose.activity.requestedOrientation
        try {
            compose.runOnUiThread {
                compose.activity.requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_LANDSCAPE
            }
            compose.waitUntil(5_000) {
                compose.activity.resources.configuration.orientation ==
                    Configuration.ORIENTATION_LANDSCAPE
            }
            compose.setContent {
                val density = LocalDensity.current
                CompositionLocalProvider(
                    LocalDensity provides androidx.compose.ui.unit.Density(density.density, 1.5f),
                ) {
                    PandaryTheme {
                        FullScreenCaptureSession(
                            mode = CaptureMode.Speak,
                            currentLocation = null,
                            processingTiming = CaptureProcessingTiming.Later,
                            quantity = null,
                            queueCount = 0,
                            hasCameraPermission = false,
                            isTakingPhoto = false,
                            recordingSeconds = 0,
                            isRecording = false,
                            acknowledgedDraft = sampleDraft().copy(textNote = "A newly added note"),
                            notice = null,
                            torchState = CameraTorchState(),
                            cameraContent = { error("Voice capture should not open the camera") },
                            onClose = {},
                            onOpenSettings = {},
                            onOpenQueue = {},
                            onRequestCameraPermission = {},
                            onToggleFlash = {},
                            onPrimaryAction = {},
                            supplementTitle = "A brass carriage clock with a long catalogue title",
                            cameraPreviewEnabled = false,
                            saveLabel = "Save & return",
                        )
                    }
                }
            }
            compose.onNodeWithTag("supplement-session-title").assertIsDisplayed()
            compose.onNodeWithText("Save & return").assertIsDisplayed()
            compose.onNodeWithContentDescription(
                "Save evidence and return to catalogue",
            ).assertIsEnabled()
            compose.onNodeWithText("Allow camera").assertDoesNotExist()
            assertWithinRoot("supplement-session-title", "capture-session")
            assertWithinRootContentDescription(
                "Save evidence and return to catalogue",
                "capture-session",
            )
            saveVisualEvidence(
                "supplement-landscape-large",
                compose.onNodeWithTag("capture-session"),
            )
        } finally {
            compose.runOnUiThread { compose.activity.requestedOrientation = originalOrientation }
        }
    }

    @Test
    fun calmHomeEntryUsesOneExplicitStartTileWithoutTheOldNestedCameraFrame() {
        var starts = 0
        compose.setContent {
            PandaryTheme {
                StartCapturingCard(
                    mode = CaptureMode.Snap,
                    onStart = { starts += 1 },
                )
            }
        }

        compose.onNodeWithText("Open camera").assertIsDisplayed()
        compose.onNodeWithText("Camera-first capture").assertDoesNotExist()
        compose.onNodeWithTag("start-camera-capture").performClick()
        compose.runOnIdle { assertEquals(1, starts) }
    }

    @Test
    fun homeKeepsLocationProcessingAndFinalizedCaptureWithoutQuantityOrNewLocationShortcut() {
        compose.setContent {
            PandaryTheme {
                CaptureHomeContent(
                    currentLocation = null,
                    lastCapture = sampleDraft(),
                    queueCount = 0,
                    mode = CaptureMode.Snap,
                    processingTiming = CaptureProcessingTiming.Now,
                    processingEnabled = true,
                    onOpenQueue = {},
                    onChooseLocation = {},
                    onStart = {},
                    onIdentifyAsUsual = {},
                )
            }
        }

        compose.onNodeWithTag("home-choose-place").assertIsDisplayed()
        compose.onNodeWithText("Choose a place").assertIsDisplayed()
        compose.onNodeWithTag("home-scan-label").assertIsDisplayed()
        // Identify now is the default and lives in Capture settings, not on home.
        compose.onNodeWithTag("processing-timing-now").assertDoesNotExist()
        compose.onNodeWithTag("identify-paused").assertDoesNotExist()
        compose.onNodeWithText("Last capture").assertIsDisplayed()
        compose.onNodeWithText("Count · Auto").assertDoesNotExist()
        compose.onNodeWithText("New place").assertDoesNotExist()
    }

    @Test
    fun cameraDeniedStillAllowsVoiceAndNoteEvidence() {
        var voiceActions = 0
        var noteActions = 0
        var settingsActions = 0
        compose.setContent {
            PandaryTheme {
                FullScreenCaptureSession(
                    mode = CaptureMode.Speak,
                    currentLocation = null,
                    processingTiming = CaptureProcessingTiming.Later,
                    quantity = 2,
                    queueCount = 0,
                    hasCameraPermission = false,
                    isTakingPhoto = false,
                    recordingSeconds = 0,
                    isRecording = false,
                    notice = null,
                    torchState = CameraTorchState(),
                    cameraContent = { Box(Modifier.fillMaxSize()) },
                    onClose = {},
                    onOpenSettings = { settingsActions += 1 },
                    onOpenQueue = {},
                    onRequestCameraPermission = {},
                    onToggleFlash = {},
                    onPrimaryAction = {},
                    onStartVoice = { voiceActions += 1 },
                    onAddNote = { noteActions += 1 },
                )
            }
        }

        compose.onNodeWithText("Camera preview is unavailable.").assertDoesNotExist()
        compose.onNodeWithText("Allow camera").assertIsDisplayed()
        compose.onNodeWithTag("camera-queue-guidance-info").assertDoesNotExist()
        compose.onNodeWithTag("camera-context-info").assertDoesNotExist()
        compose.onNodeWithContentDescription("Add voice note").performClick()
        compose.onNodeWithContentDescription("Add text note").performClick()
        compose.onNodeWithContentDescription("Add photo").assertIsNotEnabled()
        compose.runOnIdle {
            assertEquals(0, settingsActions)
            assertEquals(1, voiceActions)
            assertEquals(1, noteActions)
        }
    }

    @Test
    fun aBlockedCameraPermissionPointsToTheAppSettings() {
        var requests = 0
        compose.setContent {
            PandaryTheme {
                FullScreenCaptureSession(
                    mode = CaptureMode.Speak, currentLocation = null,
                    processingTiming = CaptureProcessingTiming.Now, quantity = null,
                    queueCount = 0, hasCameraPermission = false, isTakingPhoto = false,
                    recordingSeconds = 0, isRecording = false, notice = null,
                    torchState = CameraTorchState(),
                    cameraContent = { Box(Modifier.fillMaxSize()) },
                    onClose = {}, onOpenSettings = {}, onOpenQueue = {},
                    cameraPermissionBlocked = true,
                    onRequestCameraPermission = { requests += 1 },
                    onToggleFlash = {}, onPrimaryAction = {},
                )
            }
        }

        compose.onNodeWithText("Allow camera").assertDoesNotExist()
        compose.onNodeWithText("Open settings").performClick()
        compose.runOnIdle { assertEquals(1, requests) }
    }

    @Test
    fun voiceEvidenceAndRecordingControlsWorkWithoutCameraPermission() {
        var recording by mutableStateOf(false)
        compose.setContent {
            PandaryTheme {
                FullScreenCaptureSession(
                    mode = CaptureMode.Speak, currentLocation = null,
                    processingTiming = CaptureProcessingTiming.Now, quantity = null,
                    queueCount = 0, hasCameraPermission = false, isTakingPhoto = false,
                    recordingSeconds = 2, isRecording = recording,
                    acknowledgedDraft = sampleDraft(CapturePersistenceState.Draft).copy(
                        photoPaths = emptyList(),
                        audioPath = "/files/voice.m4a",
                    ),
                    notice = "Voice note saved locally.", torchState = CameraTorchState(),
                    cameraContent = { Box(Modifier.fillMaxSize()) },
                    onClose = {}, onOpenSettings = {}, onOpenQueue = {},
                    onRequestCameraPermission = {}, onToggleFlash = {}, onPrimaryAction = {},
                )
            }
        }
        compose.onNodeWithTag("capture-draft-evidence").assertIsDisplayed()
        compose.onNodeWithText("Voice note").assertIsDisplayed()
        compose.onNodeWithTag("camera-session-notice").assertDoesNotExist()
        compose.onNodeWithContentDescription("Save and start next item").assertIsEnabled()
        compose.runOnIdle { recording = true }
        compose.onNodeWithContentDescription("Stop recording").assertIsDisplayed()
        compose.onNodeWithText("Allow camera").assertDoesNotExist()
    }

    @Test
    fun unifiedWorkspaceHasPersistentEvidenceActionsWithoutALegacyModeMenu() {
        var placesOpened = 0
        var settingsOpened = 0
        compose.setContent {
            PandaryTheme {
                FullScreenCaptureSession(
                    mode = CaptureMode.Snap,
                    currentLocation = null,
                    processingTiming = CaptureProcessingTiming.Now,
                    quantity = null,
                    queueCount = 0,
                    hasCameraPermission = true,
                    isTakingPhoto = false,
                    recordingSeconds = 0,
                    isRecording = false,
                    notice = null,
                    torchState = CameraTorchState(),
                    cameraContent = { Box(Modifier.fillMaxSize()) },
                    onClose = {},
                    onOpenSettings = { settingsOpened += 1 },
                    onOpenPlaces = { placesOpened += 1 },
                    onOpenQueue = {},
                    onRequestCameraPermission = {},
                    onToggleFlash = {},
                    onPrimaryAction = {},
                )
            }
        }

        compose.onNodeWithText("Photo + voice").assertDoesNotExist()
        compose.onNodeWithText("Photo + note").assertDoesNotExist()
        compose.onNodeWithContentDescription("Add photo").assertIsDisplayed()
        compose.onNodeWithContentDescription("Add voice note").assertIsDisplayed()
        compose.onNodeWithContentDescription("Add text note").assertIsDisplayed()
        compose.onNodeWithContentDescription("Save and start next item").assertIsDisplayed()
        compose.onNodeWithContentDescription(
            "No place chosen. Choose a place.",
        ).assertIsDisplayed()
        compose.onNodeWithContentDescription("More camera options").assertIsDisplayed()
        compose.onNodeWithTag("camera-zoom-status").assertDoesNotExist()
        compose.onNodeWithContentDescription(
            "No place chosen. Choose a place.",
        ).performClick()
        compose.onNodeWithContentDescription("More camera options").performClick()
        compose.onNodeWithText("Identify now · Count: auto").assertIsDisplayed()
        compose.onNodeWithTag("camera-menu-settings").performClick()
        compose.runOnIdle {
            assertEquals(1, placesOpened)
            assertEquals(1, settingsOpened)
        }
    }

    @Test
    fun quickPhotoVoiceToggleHasAnAccessibleOptInState() {
        var enabled by mutableStateOf(false)
        compose.setContent {
            PandaryTheme {
                FullScreenCaptureSession(
                    mode = CaptureMode.Snap, currentLocation = null,
                    processingTiming = CaptureProcessingTiming.Now, quantity = null,
                    queueCount = 0, hasCameraPermission = true, isTakingPhoto = false,
                    recordingSeconds = 0, isRecording = false, notice = null,
                    torchState = CameraTorchState(), quickVoiceEnabled = enabled,
                    onToggleQuickVoice = { enabled = it },
                    cameraContent = { Box(Modifier.fillMaxSize()) },
                    onClose = {}, onOpenSettings = {}, onOpenQueue = {},
                    onRequestCameraPermission = {}, onToggleFlash = {}, onPrimaryAction = {},
                )
            }
        }
        compose.onNodeWithTag("quick-photo-voice-toggle").assertIsOff().performClick().assertIsOn()
        compose.onNodeWithText(
            "Photo → voice → save. Stop recording to finish.",
        ).assertIsDisplayed()
        compose.onNodeWithTag("quick-photo-voice-toggle").performClick().assertIsOff()
    }

    @Test
    fun pendingWriteDisablesSaveShutterReviewAndModeToggle() {
        compose.setContent {
            PandaryTheme {
                FullScreenCaptureSession(
                    mode = CaptureMode.Snap, currentLocation = null,
                    processingTiming = CaptureProcessingTiming.Now, quantity = null,
                    queueCount = 0, hasCameraPermission = true, isTakingPhoto = false,
                    recordingSeconds = 0, isRecording = false, notice = null,
                    torchState = CameraTorchState(), isSaving = true,
                    acknowledgedDraft = sampleDraft(CapturePersistenceState.Draft),
                    cameraContent = { Box(Modifier.fillMaxSize()) },
                    onClose = {}, onOpenSettings = {}, onOpenQueue = {},
                    onRequestCameraPermission = {}, onToggleFlash = {}, onPrimaryAction = {},
                )
            }
        }
        compose.onNodeWithContentDescription("Save and start next item").assertIsNotEnabled()
        compose.onNodeWithContentDescription("Add photo").assertIsNotEnabled()
        compose.onNodeWithTag("capture-draft-evidence").assertIsNotEnabled()
        compose.onNodeWithTag("quick-photo-voice-toggle").assertIsNotEnabled()
        compose.onNodeWithText("Saving locally…").assertIsDisplayed()
    }

    @Test
    fun evidenceReviewRemovesOneEntryWithoutDiscardingTheWholeDraft() {
        var draft by mutableStateOf(
            sampleDraft(CapturePersistenceState.Draft).copy(textNote = "Check this detail"),
        )
        compose.setContent {
            PandaryTheme {
                CaptureDraftEvidenceDialog(
                    draft = draft,
                    enabled = true,
                    onDismiss = {},
                    onRemove = { removal ->
                        if (removal ==
                            DraftEvidenceRemoval.Note
                        ) {
                            draft = draft.copy(textNote = null)
                        }
                    },
                )
            }
        }
        compose.onNodeWithText("Photo 1").assertIsDisplayed()
        compose.onNodeWithText("Text note").assertIsDisplayed()
        compose.onNodeWithContentDescription("Remove Text note").performClick()
        compose.onNodeWithText("Text note").assertDoesNotExist()
        compose.onNodeWithText("Photo 1").assertIsDisplayed()
    }

    @Test
    fun captureReplacesTheZoomIndicatorWithAnOptionalQuickVoiceToggle() {
        compose.setContent {
            PandaryTheme {
                FullScreenCaptureSession(
                    mode = CaptureMode.Snap,
                    currentLocation = null,
                    processingTiming = CaptureProcessingTiming.Now,
                    quantity = null,
                    queueCount = 0,
                    hasCameraPermission = true,
                    isTakingPhoto = false,
                    recordingSeconds = 0,
                    isRecording = false,
                    notice = null,
                    torchState = CameraTorchState(),
                    cameraContent = { Box(Modifier.fillMaxSize()) },
                    onClose = {},
                    onOpenSettings = {},
                    onOpenQueue = {},
                    onRequestCameraPermission = {},
                    onToggleFlash = {},
                    onPrimaryAction = {},
                )
            }
        }

        compose.onNodeWithTag("camera-zoom-controls").assertDoesNotExist()
        compose.onNodeWithContentDescription("Decrease camera zoom").assertDoesNotExist()
        compose.onNodeWithContentDescription("Reset camera zoom to 1x").assertDoesNotExist()
        compose.onNodeWithContentDescription("Increase camera zoom").assertDoesNotExist()
        compose.onNodeWithTag("camera-zoom-status").assertDoesNotExist()
        compose.onNodeWithContentDescription("Photo + voice").assertIsDisplayed()
    }

    @Test
    fun fullScreenCameraUsesFixedFourThreeWithoutAnAspectRatioSelector() {
        compose.setContent {
            PandaryTheme {
                FullScreenCaptureSession(
                    mode = CaptureMode.Snap,
                    currentLocation = null,
                    processingTiming = CaptureProcessingTiming.Now,
                    quantity = null,
                    queueCount = 0,
                    hasCameraPermission = true,
                    isTakingPhoto = false,
                    recordingSeconds = 0,
                    isRecording = false,
                    notice = null,
                    torchState = CameraTorchState(),
                    cameraContent = { Box(Modifier.fillMaxSize()) },
                    onClose = {},
                    onOpenSettings = {},
                    onOpenQueue = {},
                    onRequestCameraPermission = {},
                    onToggleFlash = {},
                    onPrimaryAction = {},
                )
            }
        }

        compose.onNodeWithTag("camera-aspect-ratio-selector").assertDoesNotExist()
        compose.onNodeWithTag("camera-aspect-ratio-FourThree").assertDoesNotExist()
        compose.onNodeWithTag("camera-aspect-ratio-Square").assertDoesNotExist()
        compose.onNodeWithTag("camera-aspect-ratio-Wide").assertDoesNotExist()
        compose.onNodeWithTag("camera-zoom-status").assertDoesNotExist()
        compose.onNodeWithTag("camera-session-notice").assertDoesNotExist()
        // Photo mode carries no standing instruction; it lives in Camera help.
        compose.onNodeWithTag("camera-queue-guidance-info").assertDoesNotExist()
    }

    @Test
    fun restoredPhotoDraftKeepsShutterAsAddPhotoAndShowsEveryEvidenceAction() {
        var shutterAddsPhoto = 0
        var closes = 0
        var addsVoice = 0
        var addsNote = 0
        var saves = 0
        var discards = 0
        compose.setContent {
            PandaryTheme {
                FullScreenCaptureSession(
                    mode = CaptureMode.Snap,
                    currentLocation = null,
                    processingTiming = CaptureProcessingTiming.Now,
                    quantity = null,
                    queueCount = 0,
                    hasCameraPermission = true,
                    isTakingPhoto = false,
                    recordingSeconds = 0,
                    isRecording = false,
                    acknowledgedDraft = sampleDraft(CapturePersistenceState.Draft),
                    notice = null,
                    torchState = CameraTorchState(),
                    cameraContent = { Box(Modifier.fillMaxSize()) },
                    onClose = { closes += 1 },
                    onOpenSettings = {},
                    onOpenQueue = {},
                    onRequestCameraPermission = {},
                    onToggleFlash = {},
                    onPrimaryAction = { shutterAddsPhoto += 1 },
                    onStartVoice = { addsVoice += 1 },
                    onAddNote = { addsNote += 1 },
                    onSaveAndNext = { saves += 1 },
                    onDiscard = { discards += 1 },
                )
            }
        }

        compose.onNodeWithContentDescription("Add photo").performClick()
        compose.onNodeWithContentDescription("Add voice note").performClick()
        compose.onNodeWithContentDescription("Add text note").performClick()
        compose.onNodeWithContentDescription("Save and start next item").performClick()
        compose.onNodeWithContentDescription("Discard active draft").performClick()
        compose.onNodeWithContentDescription("Close capture session").performClick()
        compose.runOnIdle {
            assertEquals(1, shutterAddsPhoto)
            assertEquals(1, addsVoice)
            assertEquals(1, addsNote)
            assertEquals(1, saves)
            assertEquals(1, discards)
            assertEquals(1, closes)
        }
    }

    @Test
    fun closeDraftChoicesRequireAnExplicitSaveAndOfferRecoverableClose() {
        var saves = 0
        var keeps = 0
        var discards = 0
        compose.setContent {
            PandaryTheme {
                CaptureDraftCloseDialog(
                    saveEnabled = true,
                    onSaveAndClose = { saves += 1 },
                    onKeepDraftAndClose = { keeps += 1 },
                    onDiscard = { discards += 1 },
                )
            }
        }

        compose.onNodeWithText("Save & close").performClick()
        compose.onNodeWithText("Keep draft & close").performClick()
        compose.onNodeWithText("Discard").performClick()
        compose.runOnIdle {
            assertEquals(1, saves)
            assertEquals(1, keeps)
            assertEquals(1, discards)
        }
    }

    @Test
    fun closeDraftChoicesStayReachableInsideABoundedLandscapeDialog() {
        val landscape = Configuration().apply {
            orientation = Configuration.ORIENTATION_LANDSCAPE
            fontScale = 1.5f
        }
        compose.setContent {
            CompositionLocalProvider(LocalConfiguration provides landscape) {
                PandaryTheme {
                    CaptureDraftCloseDialog(
                        saveEnabled = true,
                        onSaveAndClose = {},
                        onKeepDraftAndClose = {},
                        onDiscard = {},
                    )
                }
            }
        }

        val root = compose.onNodeWithTag(
            "capture-draft-close-dialog-window",
        ).fetchSemanticsNode().boundsInRoot
        val dialog = compose.onNodeWithTag(
            "capture-draft-close-dialog",
        ).fetchSemanticsNode().boundsInRoot
        assertTrue(
            "draft dialog should fit horizontally inside the window",
            dialog.left >= root.left && dialog.right <= root.right,
        )
        assertTrue(
            "draft dialog should fit vertically inside the window",
            dialog.top >= root.top && dialog.bottom <= root.bottom,
        )
        compose.onNodeWithText("Save & close").performScrollTo().assertIsDisplayed()
        compose.onNodeWithText("Keep draft & close").performScrollTo().assertIsDisplayed()
        compose.onNodeWithText("Discard").performScrollTo().assertIsDisplayed()
    }

    @Test
    fun photoVoiceReviewAndFrozenNoteExposeExplicitFinishChoices() {
        var saveVoice = 0
        var usePhotosOnly = 0
        var addPhoto = 0
        var discard = 0
        compose.setContent {
            PandaryTheme {
                FullScreenCaptureSession(
                    mode = CaptureMode.SnapAndSpeak,
                    currentLocation = null,
                    processingTiming = CaptureProcessingTiming.Now,
                    quantity = null,
                    queueCount = 0,
                    hasCameraPermission = true,
                    isTakingPhoto = false,
                    recordingSeconds = 0,
                    isRecording = false,
                    isReviewingVoice = true,
                    acknowledgedDraft = sampleDraft(CapturePersistenceState.Draft),
                    notice = null,
                    torchState = CameraTorchState(),
                    cameraContent = { Box(Modifier.fillMaxSize()) },
                    onClose = {},
                    onOpenSettings = {},
                    onOpenQueue = {},
                    onRequestCameraPermission = {},
                    onToggleFlash = {},
                    onPrimaryAction = {},
                    onSaveWithVoice = { saveVoice += 1 },
                    onUsePhotosOnly = { usePhotosOnly += 1 },
                    onAddPhoto = { addPhoto += 1 },
                    onDiscard = { discard += 1 },
                )
            }
        }

        compose.onNodeWithText("Save with voice").performClick()
        compose.onNodeWithText("Use photos only").performClick()
        compose.onNodeWithText("+ Photo").performClick()
        compose.onNodeWithText("Discard item").performClick()
        compose.runOnIdle {
            assertEquals(1, saveVoice)
            assertEquals(1, usePhotosOnly)
            assertEquals(1, addPhoto)
            assertEquals(1, discard)
        }
    }

    @Test
    fun frozenNoteExposesExplicitFinishChoices() {
        compose.setContent {
            PandaryTheme {
                DraftNoteDialog(
                    onSaveWithNote = {},
                    onKeepWorking = {},
                    onAddPhoto = {},
                    onDiscard = {},
                )
            }
        }
        compose.onNodeWithText("Add note").assertIsDisplayed()
        compose.onNodeWithText("Keep documenting").assertIsDisplayed()
        compose.onNodeWithText("+ Photo").assertIsDisplayed()
        compose.onNodeWithText("Discard item").assertIsDisplayed()
    }

    @Test
    fun failedVoicePersistenceRetriesFromThePersistentVoiceControl() {
        var retries = 0
        var discards = 0
        compose.setContent {
            PandaryTheme {
                FullScreenCaptureSession(
                    mode = CaptureMode.SnapAndSpeak,
                    currentLocation = null,
                    processingTiming = CaptureProcessingTiming.Now,
                    quantity = null,
                    queueCount = 0,
                    hasCameraPermission = true,
                    isTakingPhoto = false,
                    recordingSeconds = 0,
                    isRecording = false,
                    isReviewingVoice = false,
                    voiceReviewNeedsRetry = true,
                    acknowledgedDraft = sampleDraft(CapturePersistenceState.Draft),
                    notice = null,
                    torchState = CameraTorchState(),
                    cameraContent = { Box(Modifier.fillMaxSize()) },
                    onClose = {},
                    onOpenSettings = {},
                    onOpenQueue = {},
                    onRequestCameraPermission = {},
                    onToggleFlash = {},
                    onPrimaryAction = {},
                    onVoiceAction = { retries += 1 },
                    onDiscard = { discards += 1 },
                )
            }
        }

        compose.onNodeWithContentDescription("Retry saving voice").performClick()
        compose.onNodeWithContentDescription("Add photo").assertIsNotEnabled()
        compose.onNodeWithContentDescription("Add text note").assertIsNotEnabled()
        compose.onNodeWithContentDescription("Discard active draft").performClick()
        compose.runOnIdle {
            assertEquals(1, retries)
            assertEquals(1, discards)
        }
    }

    @Test
    fun inFlightVoicePersistenceIsNonInteractiveAndExplainsTheDurableSave() {
        compose.setContent {
            PandaryTheme {
                FullScreenCaptureSession(
                    mode = CaptureMode.SnapAndSpeak,
                    currentLocation = null,
                    processingTiming = CaptureProcessingTiming.Now,
                    quantity = null,
                    queueCount = 0,
                    hasCameraPermission = true,
                    isTakingPhoto = false,
                    recordingSeconds = 0,
                    isRecording = false,
                    isReviewingVoice = true,
                    voiceReviewSaving = true,
                    acknowledgedDraft = sampleDraft(CapturePersistenceState.Draft),
                    notice = null,
                    torchState = CameraTorchState(),
                    cameraContent = { Box(Modifier.fillMaxSize()) },
                    onClose = {},
                    onOpenSettings = {},
                    onOpenQueue = {},
                    onRequestCameraPermission = {},
                    onToggleFlash = {},
                    onPrimaryAction = {},
                )
            }
        }

        compose.onNodeWithText("Saving the voice note locally…").assertIsDisplayed()
        compose.onNodeWithText("Saving voice locally…").assertIsDisplayed()
        compose.onNodeWithText("Discard item").assertDoesNotExist()
    }

    @Test
    fun recoveredVoiceOnlyKeepsTheShutterForPhotosAndRetriesFromVoiceControl() {
        var retries = 0
        var shutterAddsPhoto = 0
        compose.setContent {
            PandaryTheme {
                FullScreenCaptureSession(
                    mode = CaptureMode.Speak,
                    currentLocation = null,
                    processingTiming = CaptureProcessingTiming.Now,
                    quantity = null,
                    queueCount = 0,
                    hasCameraPermission = true,
                    isTakingPhoto = false,
                    recordingSeconds = 0,
                    isRecording = false,
                    isRetryingVoiceOnly = true,
                    acknowledgedDraft = sampleDraft(CapturePersistenceState.Draft),
                    notice = "Recovered a voice recording. Retry saving voice to keep it.",
                    torchState = CameraTorchState(),
                    cameraContent = { Box(Modifier.fillMaxSize()) },
                    onClose = {},
                    onOpenSettings = {},
                    onOpenQueue = {},
                    onRequestCameraPermission = {},
                    onToggleFlash = {},
                    onPrimaryAction = { shutterAddsPhoto += 1 },
                    onVoiceAction = { retries += 1 },
                )
            }
        }

        compose.onNodeWithContentDescription("Add photo").assertIsNotEnabled()
        compose.onNodeWithContentDescription("Retry saving voice").performClick()
        compose.runOnIdle {
            assertEquals(1, retries)
            assertEquals(0, shutterAddsPhoto)
        }
    }

    @Test
    fun recordingUsesOnlyTheDedicatedStopActionAndConfirmsCloseCancellation() {
        var shutterAddsPhoto = 0
        var stopsRecording = 0
        var closes = 0
        var cancelsAndCloses = 0
        var placesOpened = 0
        var settingsOpened = 0
        compose.setContent {
            PandaryTheme {
                FullScreenCaptureSession(
                    mode = CaptureMode.SnapAndSpeak,
                    currentLocation = null,
                    processingTiming = CaptureProcessingTiming.Now,
                    quantity = null,
                    queueCount = 0,
                    hasCameraPermission = true,
                    isTakingPhoto = false,
                    recordingSeconds = 3,
                    isRecording = true,
                    acknowledgedDraft = sampleDraft(CapturePersistenceState.Draft),
                    notice = null,
                    torchState = CameraTorchState(),
                    cameraContent = { Box(Modifier.fillMaxSize()) },
                    onClose = { closes += 1 },
                    onCancelRecordingAndClose = { cancelsAndCloses += 1 },
                    onOpenSettings = { settingsOpened += 1 },
                    onOpenPlaces = { placesOpened += 1 },
                    onOpenQueue = {},
                    onRequestCameraPermission = {},
                    onToggleFlash = {},
                    onPrimaryAction = { shutterAddsPhoto += 1 },
                    onVoiceAction = { stopsRecording += 1 },
                )
            }
        }

        compose.onNodeWithTag("camera-recording-action-surface").assertIsDisplayed()
        compose.onNodeWithText("Stop recording").assertIsDisplayed()
        compose.onNodeWithContentDescription("Add photo").assertDoesNotExist()
        compose.onNodeWithContentDescription("Add voice note").assertDoesNotExist()
        compose.onNodeWithContentDescription("Add text note").assertDoesNotExist()
        compose.onNodeWithContentDescription("Save and start next item").assertDoesNotExist()
        compose.onNodeWithContentDescription("Discard active draft").assertDoesNotExist()
        // While recording the place chip is inert: it has no click action at all.
        compose.onNodeWithContentDescription(
            "No place chosen. Choose a place.",
        ).assertHasNoClickAction()
        compose.onNodeWithContentDescription("More camera options").assertIsNotEnabled()
        compose.onNodeWithContentDescription("Stop recording").performClick()
        compose.onNodeWithContentDescription("Close capture session").performClick()
        compose.onNodeWithText("Cancel recording and close?").assertIsDisplayed()
        compose.onNodeWithText(
            "The in-progress recording will be cancelled and its audio will not be saved. " +
                "Existing draft evidence remains safe.",
        )
            .assertIsDisplayed()
        compose.onNodeWithText("Keep recording").performClick()
        compose.onNodeWithContentDescription("Close capture session").performClick()
        compose.onNodeWithText("Cancel recording").performClick()
        compose.runOnIdle {
            assertEquals(0, shutterAddsPhoto)
            assertEquals(1, stopsRecording)
            assertEquals(0, closes)
            assertEquals(1, cancelsAndCloses)
            assertEquals(0, placesOpened)
            assertEquals(0, settingsOpened)
        }
    }

    @Test
    fun landscapeEvidenceControlsFitWithoutAScrollAction() {
        val landscape = Configuration().apply { orientation = Configuration.ORIENTATION_LANDSCAPE }
        compose.setContent {
            CompositionLocalProvider(LocalConfiguration provides landscape) {
                PandaryTheme {
                    FullScreenCaptureSession(
                        mode = CaptureMode.Snap,
                        currentLocation = null,
                        processingTiming = CaptureProcessingTiming.Now,
                        quantity = null,
                        queueCount = 0,
                        hasCameraPermission = true,
                        isTakingPhoto = false,
                        recordingSeconds = 0,
                        isRecording = false,
                        acknowledgedDraft = sampleDraft(CapturePersistenceState.Draft),
                        notice = null,
                        torchState = CameraTorchState(),
                        cameraContent = { Box(Modifier.fillMaxSize()) },
                        onClose = {},
                        onOpenSettings = {},
                        onOpenQueue = {},
                        onRequestCameraPermission = {},
                        onToggleFlash = {},
                        onPrimaryAction = {},
                    )
                }
            }
        }

        compose.onNodeWithTag("capture-evidence-actions-landscape").assert(
            SemanticsMatcher("has no scroll action") { node ->
                !node.config.contains(SemanticsActions.ScrollBy)
            },
        )
        compose.onNodeWithContentDescription("Add photo").assertIsDisplayed()
        compose.onNodeWithContentDescription("Add voice note").assertIsDisplayed()
        compose.onNodeWithContentDescription("Add text note").assertIsDisplayed()
        compose.onNodeWithContentDescription("Save and start next item").assertIsDisplayed()
        compose.onNodeWithContentDescription("Discard active draft").assertIsDisplayed()
    }

    @Test
    fun routinePhotoSuccessNoticeCollapsesIntoDraftGuidanceInPortrait() {
        val portrait = Configuration().apply { orientation = Configuration.ORIENTATION_PORTRAIT }
        compose.setContent {
            CompositionLocalProvider(LocalConfiguration provides portrait) {
                PandaryTheme {
                    FullScreenCaptureSession(
                        mode = CaptureMode.Snap,
                        currentLocation = null,
                        processingTiming = CaptureProcessingTiming.Now,
                        quantity = null,
                        queueCount = 0,
                        hasCameraPermission = true,
                        isTakingPhoto = false,
                        recordingSeconds = 0,
                        isRecording = false,
                        acknowledgedDraft = sampleDraft(CapturePersistenceState.Draft),
                        notice = "Photo saved locally. Add more evidence or save and continue.",
                        torchState = CameraTorchState(),
                        cameraContent = { Box(Modifier.fillMaxSize()) },
                        onClose = {},
                        onOpenSettings = {},
                        onOpenQueue = {},
                        onRequestCameraPermission = {},
                        onToggleFlash = {},
                        onPrimaryAction = {},
                    )
                }
            }
        }

        compose.onNodeWithTag("camera-session-notice").assertDoesNotExist()
        compose.onNodeWithText(
            "Evidence saved locally. Add more or save and continue.",
        ).assertDoesNotExist()
        compose.onNodeWithTag("capture-draft-evidence").assertIsDisplayed()
        compose.onNodeWithText("1 photo").assertIsDisplayed()
    }

    @Test
    fun finalizedQueuedGuidanceUsesOneLineWithoutRoutineSuccessNoticeInLandscape() {
        val landscape = Configuration().apply { orientation = Configuration.ORIENTATION_LANDSCAPE }
        compose.setContent {
            CompositionLocalProvider(LocalConfiguration provides landscape) {
                PandaryTheme {
                    FullScreenCaptureSession(
                        mode = CaptureMode.Snap,
                        currentLocation = null,
                        processingTiming = CaptureProcessingTiming.Now,
                        quantity = null,
                        queueCount = 2,
                        hasCameraPermission = true,
                        isTakingPhoto = false,
                        recordingSeconds = 0,
                        isRecording = false,
                        notice = "Saved locally. Ready for another capture.",
                        torchState = CameraTorchState(),
                        cameraContent = { Box(Modifier.fillMaxSize()) },
                        onClose = {},
                        onOpenSettings = {},
                        onOpenQueue = {},
                        onRequestCameraPermission = {},
                        onToggleFlash = {},
                        onPrimaryAction = {},
                    )
                }
            }
        }

        compose.onNodeWithTag("camera-session-notice").assertDoesNotExist()
        compose.onNodeWithText("2 queued").assertIsDisplayed()
        compose.onNodeWithText(
            "Tap the shutter to add a photo, then save when this item is complete.",
        ).assertDoesNotExist()
        compose.onNodeWithContentDescription("More camera options").performClick()
        compose.onNodeWithTag("camera-menu-help").performClick()
        compose.onNodeWithText("Camera help").assertIsDisplayed()
        compose.onNodeWithText(
            "Pinch to zoom. More holds capture settings and the rotation lock.",
        )
            .performScrollTo()
            .assertIsDisplayed()
        compose.onNodeWithText(
            "The place at the top is where new items are saved. Tap it to change it, " +
                "or scan a box label.",
        )
            .performScrollTo()
            .assertIsDisplayed()
    }

    @Test
    fun landscapeKeepsCriticalNoticeWhileHidingRoutineGuidance() {
        val landscape = Configuration().apply { orientation = Configuration.ORIENTATION_LANDSCAPE }
        compose.setContent {
            CompositionLocalProvider(LocalConfiguration provides landscape) {
                PandaryTheme {
                    FullScreenCaptureSession(
                        mode = CaptureMode.Snap,
                        currentLocation = null,
                        processingTiming = CaptureProcessingTiming.Now,
                        quantity = null,
                        queueCount = 0,
                        hasCameraPermission = true,
                        isTakingPhoto = false,
                        recordingSeconds = 0,
                        isRecording = false,
                        notice = "Couldn’t save this photo locally. Try again.",
                        torchState = CameraTorchState(),
                        cameraContent = { Box(Modifier.fillMaxSize()) },
                        onClose = {},
                        onOpenSettings = {},
                        onOpenQueue = {},
                        onRequestCameraPermission = {},
                        onToggleFlash = {},
                        onPrimaryAction = {},
                    )
                }
            }
        }

        compose.onNodeWithText("Couldn’t save this photo locally. Try again.").assertIsDisplayed()
        compose.onNodeWithTag("camera-queue-guidance-info").assertDoesNotExist()
        compose.onNodeWithContentDescription("More camera options").performClick()
        compose.onNodeWithTag("camera-menu-help").assertIsDisplayed()
    }

    @Test
    fun actionablePhotoFailureNoticeRemainsVisibleAboveCameraGuidance() {
        compose.setContent {
            PandaryTheme {
                FullScreenCaptureSession(
                    mode = CaptureMode.SnapAndSpeak,
                    currentLocation = null,
                    processingTiming = CaptureProcessingTiming.Now,
                    quantity = null,
                    queueCount = 0,
                    hasCameraPermission = true,
                    isTakingPhoto = false,
                    recordingSeconds = 0,
                    isRecording = false,
                    notice = "Couldn’t save this photo locally. Try again.",
                    torchState = CameraTorchState(),
                    cameraContent = { Box(Modifier.fillMaxSize()) },
                    onClose = {},
                    onOpenSettings = {},
                    onOpenQueue = {},
                    onRequestCameraPermission = {},
                    onToggleFlash = {},
                    onPrimaryAction = {},
                )
            }
        }

        compose.onNodeWithTag("camera-session-notice").assertIsDisplayed()
        compose.onNodeWithText("Couldn’t save this photo locally. Try again.").assertIsDisplayed()
        compose.onNodeWithTag("camera-queue-guidance-info").assertIsDisplayed()
    }

    @Test
    fun portraitCameraInformationStaysOutsideTheFixedPreviewBounds() {
        val portrait = Configuration().apply { orientation = Configuration.ORIENTATION_PORTRAIT }
        compose.setContent {
            CompositionLocalProvider(LocalConfiguration provides portrait) {
                PandaryTheme {
                    FullScreenCaptureSession(
                        mode = CaptureMode.Snap,
                        currentLocation = null,
                        processingTiming = CaptureProcessingTiming.Now,
                        quantity = null,
                        queueCount = 2,
                        hasCameraPermission = true,
                        isTakingPhoto = false,
                        recordingSeconds = 0,
                        isRecording = false,
                        notice = null,
                        torchState = CameraTorchState(),
                        cameraContent = { Box(Modifier.fillMaxSize()) },
                        onClose = {},
                        onOpenSettings = {},
                        onOpenQueue = {},
                        onRequestCameraPermission = {},
                        onToggleFlash = {},
                        onPrimaryAction = {},
                    )
                }
            }
        }

        compose.onNodeWithTag("camera-preview-bounds").assertIsDisplayed()
        compose.onNodeWithTag("camera-queue-guidance-info").assertIsDisplayed()
        assertOutsidePreview("camera-queue-guidance-info")
        assertOutsidePreview("camera-portrait-action-chrome")
        assertWithinRoot("camera-top-controls", rootTag = "camera-layout-portrait")
        assertWithinRoot("capture-evidence-actions-portrait", rootTag = "camera-layout-portrait")
        assertWithinRoot("camera-primary-action", rootTag = "camera-layout-portrait")
    }

    @Test
    fun landscapeCameraInformationUsesTheDerivedSideLetterboxAndControlsStayInBounds() {
        val originalOrientation = compose.activity.requestedOrientation
        try {
            compose.runOnUiThread {
                compose.activity.requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_LANDSCAPE
            }
            compose.waitUntil(timeoutMillis = 5_000) {
                compose.activity.resources.configuration.orientation ==
                    Configuration.ORIENTATION_LANDSCAPE
            }
            keepAuditActivityAwake()
            compose.setContent {
                PandaryTheme {
                    FullScreenCaptureSession(
                        mode = CaptureMode.Snap,
                        currentLocation = null,
                        processingTiming = CaptureProcessingTiming.Now,
                        quantity = null,
                        queueCount = 2,
                        hasCameraPermission = true,
                        isTakingPhoto = false,
                        recordingSeconds = 0,
                        isRecording = false,
                        notice = null,
                        torchState = CameraTorchState(),
                        cameraContent = { Box(Modifier.fillMaxSize()) },
                        onClose = {},
                        onOpenSettings = {},
                        onOpenQueue = {},
                        onRequestCameraPermission = {},
                        onToggleFlash = {},
                        onPrimaryAction = {},
                    )
                }
            }

            compose.onNodeWithTag("camera-preview-bounds").assertIsDisplayed()
            compose.onNodeWithTag("camera-queue-guidance-info").assertIsDisplayed()
            val preview = compose.onNodeWithTag(
                "camera-preview-bounds",
            ).fetchSemanticsNode().boundsInRoot
            val actionRail = compose.onNodeWithTag(
                "camera-landscape-action-rail",
            ).fetchSemanticsNode().boundsInRoot
            val shutter = compose.onNodeWithTag(
                "camera-primary-action",
            ).fetchSemanticsNode().boundsInRoot
            assertOutsidePreview("camera-queue-guidance-info")
            compose.onNodeWithText("2 queued").assertIsDisplayed()
            assertWithinRoot("camera-top-controls", rootTag = "camera-layout-landscape")
            assertWithinRoot(
                "capture-evidence-actions-landscape",
                rootTag = "camera-layout-landscape",
            )
            assertWithinRoot(
                "camera-landscape-action-controls",
                rootTag = "camera-layout-landscape",
            )
            assertOutsidePreview("camera-landscape-action-controls")
            assertWithinRoot("camera-primary-action", rootTag = "camera-layout-landscape")
            assertTrue(
                "shutter should stay inside the right action rail",
                shutter.left >= actionRail.left && shutter.right <= actionRail.right,
            )
            saveVisualEvidence(
                "camera-landscape-controls",
                compose.onNodeWithTag("camera-layout-landscape"),
            )
            assertOutsidePreview("camera-primary-action")
            compose.onNodeWithTag("camera-landscape-bottom-chrome").assertDoesNotExist()
            listOf(
                "Add voice note",
                "Add text note",
                "Save and start next item",
                "Discard active draft",
            ).forEach { description ->
                compose.onNodeWithContentDescription(description).assertIsDisplayed()
                assertOutsidePreviewContentDescription(description)
                assertWithinRootContentDescription(description, rootTag = "camera-layout-landscape")
                val control = compose.onNodeWithContentDescription(
                    description,
                ).fetchSemanticsNode().boundsInRoot
                assertTrue(
                    "$description should stay in the upper action grid",
                    control.top < actionRail.center.y,
                )
                // The grid's wrapper spans the rail; compare the actual button bounds.
                assertTrue("shutter should stay below $description", shutter.top >= control.bottom)
            }
        } finally {
            compose.runOnUiThread {
                compose.activity.requestedOrientation = originalOrientation
            }
        }
    }

    @Test
    fun narrowLandscapeFallbackKeepsActionsInTheReservedBottomChrome() {
        compose.setContent {
            PandaryTheme {
                Box(
                    modifier = Modifier
                        .requiredWidth(520.dp)
                        .requiredHeight(360.dp)
                        .testTag("narrow-landscape-root"),
                ) {
                    LandscapeLiveCameraLayout(
                        outputRatio = CameraOutputRatio(width = 4, height = 3),
                        cameraContent = { Box(Modifier.fillMaxSize()) },
                        topControls = {
                            Row(
                                Modifier
                                    .fillMaxWidth()
                                    .padding(horizontal = 8.dp, vertical = 4.dp)
                                    .testTag("camera-top-controls"),
                                horizontalArrangement = Arrangement.spacedBy(8.dp),
                            ) {
                                repeat(5) { Box(Modifier.size(48.dp)) }
                            }
                        },
                        sessionInfo = {
                            Column(Modifier.testTag("camera-session-info")) {
                                Text(
                                    "2 safely queued · Tap the shutter to add a photo.",
                                    Modifier.testTag("camera-queue-guidance-info"),
                                )
                            }
                        },
                        bottomContent = null,
                        actionContent = {
                            Box(Modifier.fillMaxSize().testTag("camera-landscape-action-controls"))
                        },
                        primaryAction = {
                            Box(Modifier.size(86.dp).testTag("camera-primary-action"))
                        },
                    )
                }
            }
        }

        val root = compose.onNodeWithTag("narrow-landscape-root").fetchSemanticsNode().boundsInRoot
        val preview = compose.onNodeWithTag(
            "camera-preview-bounds",
        ).fetchSemanticsNode().boundsInRoot
        val rail = compose.onNodeWithTag(
            "camera-landscape-action-rail",
        ).fetchSemanticsNode().boundsInRoot
        val actions = compose.onNodeWithTag(
            "camera-landscape-action-controls",
        ).fetchSemanticsNode().boundsInRoot

        assertTrue(
            "fallback action rail should stay in the root",
            rail.left >= root.left && rail.right <= root.right,
        )
        assertTrue("fallback action rail should be below the preview", rail.top >= preview.bottom)
        assertTrue(
            "fallback controls should stay in the reserved rail",
            actions.left >= rail.left && actions.right <= rail.right,
        )
        assertTrue(
            "fallback controls should not overlap the preview",
            actions.top >= preview.bottom,
        )
        assertTrue(
            "fallback preview should remain usable",
            preview.height >= 96f && preview.width >= 128f,
        )
    }

    @Test
    fun narrowLandscapeDraftFailureReplacesTheReservedActionChrome() {
        compose.setContent {
            PandaryTheme {
                Box(
                    modifier = Modifier
                        .requiredWidth(520.dp)
                        .requiredHeight(360.dp)
                        .testTag("narrow-draft-root"),
                ) {
                    LandscapeLiveCameraLayout(
                        outputRatio = CameraOutputRatio(width = 4, height = 3),
                        cameraContent = { Box(Modifier.fillMaxSize()) },
                        topControls = {
                            Row(
                                Modifier
                                    .fillMaxWidth()
                                    .padding(horizontal = 8.dp, vertical = 4.dp)
                                    .testTag("camera-top-controls"),
                                horizontalArrangement = Arrangement.spacedBy(8.dp),
                            ) {
                                repeat(5) { Box(Modifier.size(48.dp)) }
                            }
                        },
                        sessionInfo = {
                            Text("Camera waiting", Modifier.testTag("camera-session-info"))
                        },
                        bottomContent = {
                            Text(
                                "Discard empty voice draft",
                                Modifier.testTag("draft-bottom-content"),
                            )
                        },
                        actionContent = {
                            Box(Modifier.fillMaxSize().testTag("camera-landscape-action-controls"))
                        },
                        primaryAction = {
                            Box(Modifier.size(86.dp).testTag("camera-primary-action"))
                        },
                    )
                }
            }
        }

        val rail = compose.onNodeWithTag(
            "camera-landscape-action-rail",
        ).fetchSemanticsNode().boundsInRoot
        val draft = compose.onNodeWithTag("draft-bottom-content").fetchSemanticsNode().boundsInRoot
        assertTrue(
            "draft controls should replace, not follow, the action rail",
            draft.top >= rail.top && draft.bottom <= rail.bottom,
        )
        compose.onNodeWithTag("camera-landscape-action-controls").assertDoesNotExist()
        compose.onNodeWithTag("camera-primary-action").assertDoesNotExist()
    }

    @Test
    fun outerPreviewUsesAuthoritativeOutputRatioWhenConfigurationDisagrees() {
        val landscape = Configuration().apply { orientation = Configuration.ORIENTATION_LANDSCAPE }
        compose.setContent {
            CompositionLocalProvider(LocalConfiguration provides landscape) {
                PandaryTheme {
                    FullScreenCaptureSession(
                        mode = CaptureMode.Snap,
                        currentLocation = null,
                        processingTiming = CaptureProcessingTiming.Now,
                        quantity = null,
                        queueCount = 2,
                        hasCameraPermission = true,
                        isTakingPhoto = false,
                        recordingSeconds = 0,
                        isRecording = false,
                        notice = null,
                        torchState = CameraTorchState(),
                        outputRatio = CameraOutputRatio(width = 3, height = 4),
                        cameraContent = { Box(Modifier.fillMaxSize()) },
                        onClose = {},
                        onOpenSettings = {},
                        onOpenQueue = {},
                        onRequestCameraPermission = {},
                        onToggleFlash = {},
                        onPrimaryAction = {},
                    )
                }
            }
        }

        compose.waitForIdle()
        val preview = compose.onNodeWithTag(
            "camera-preview-bounds",
        ).fetchSemanticsNode().boundsInRoot
        assertTrue(
            "the authoritative portrait output must stay portrait",
            preview.width < preview.height,
        )
        assertEquals(3f / 4f, preview.width / preview.height, 0.02f)
        compose.onNodeWithTag("camera-queue-guidance-info").assertIsDisplayed()
        assertOutsidePreview("camera-queue-guidance-info")
    }

    @Test
    fun wideShortLandscapeConstraintsReserveAReadableRailAndKeepTheFourThreeFrame() {
        var minimumRailPx = 0f
        var actionRailPx = 0f
        var safeVerticalInsetPx = 0f
        compose.setContent {
            val density = LocalDensity.current
            minimumRailPx = with(density) { 192.dp.toPx() }
            actionRailPx = with(density) { 120.dp.toPx() }
            safeVerticalInsetPx = (
                WindowInsets.safeDrawing.getTop(density) +
                    WindowInsets.safeDrawing.getBottom(density)
                ).toFloat()
            PandaryTheme {
                Box(
                    modifier = Modifier
                        .requiredWidth(640.dp)
                        .requiredHeight(360.dp)
                        .testTag("wide-landscape-root"),
                ) {
                    LandscapeLiveCameraLayout(
                        outputRatio = CameraOutputRatio(width = 4, height = 3),
                        cameraContent = { Box(Modifier.fillMaxSize()) },
                        topControls = {
                            Box(Modifier.size(48.dp).testTag("camera-top-controls"))
                        },
                        sessionInfo = {
                            Column(Modifier.testTag("camera-session-info")) {
                                Text(
                                    "2 safely queued · Tap the shutter to add a photo.",
                                    Modifier.testTag("camera-queue-guidance-info"),
                                )
                            }
                        },
                        bottomContent = null,
                        actionContent = {
                            Box(Modifier.fillMaxSize().testTag("camera-landscape-action-controls"))
                        },
                        primaryAction = {
                            Box(Modifier.size(86.dp).testTag("camera-primary-action"))
                        },
                    )
                }
            }
        }

        val root = compose.onNodeWithTag("wide-landscape-root").fetchSemanticsNode().boundsInRoot
        val rail = compose.onNodeWithTag("camera-landscape-rail").fetchSemanticsNode().boundsInRoot
        val actionRail = compose.onNodeWithTag(
            "camera-landscape-action-rail",
        ).fetchSemanticsNode().boundsInRoot
        val stage = compose.onNodeWithTag("camera-preview-stage").fetchSemanticsNode().boundsInRoot
        val preview = compose.onNodeWithTag(
            "camera-preview-bounds",
        ).fetchSemanticsNode().boundsInRoot
        val controls = compose.onNodeWithTag(
            "camera-top-controls",
        ).fetchSemanticsNode().boundsInRoot
        val shutter = compose.onNodeWithTag(
            "camera-primary-action",
        ).fetchSemanticsNode().boundsInRoot
        assertTrue(
            "rail should keep density-independent minimum width",
            rail.width >= minimumRailPx,
        )
        assertTrue(
            "action rail should fit two compact 48dp controls",
            actionRail.width >= actionRailPx,
        )
        assertTrue(
            "preview should keep the central landscape width",
            preview.width >= root.width * 0.5f,
        )
        assertEquals(4f / 3f, preview.width / preview.height, 0.02f)
        assertEquals(
            "ordinary side-rail preview stage should use the full safe height",
            root.height - safeVerticalInsetPx,
            stage.height,
            1f,
        )
        assertTrue(
            "controls must remain in the rail",
            controls.left >= rail.left && controls.right <= rail.right,
        )
        assertTrue("action rail must remain outside the preview", actionRail.left >= preview.right)
        assertTrue(
            "shutter must remain in the action rail",
            shutter.left >= actionRail.left && shutter.right <= actionRail.right,
        )
        assertTrue("shutter must remain below the action grid", shutter.top >= actionRail.center.y)
        compose.onNodeWithTag("camera-landscape-bottom-chrome").assertDoesNotExist()
        assertOutsidePreview("camera-queue-guidance-info")
    }

    private fun assertOutsidePreview(tag: String) {
        val preview = compose.onNodeWithTag(
            "camera-preview-bounds",
        ).fetchSemanticsNode().boundsInRoot
        val info = compose.onNodeWithTag(tag).fetchSemanticsNode().boundsInRoot
        assertTrue(
            "$tag should not overlap the live camera preview: info=$info preview=$preview",
            info.right <= preview.left || info.left >= preview.right ||
                info.bottom <= preview.top || info.top >= preview.bottom,
        )
    }

    private fun assertOutsidePreviewContentDescription(description: String) {
        val preview = compose.onNodeWithTag(
            "camera-preview-bounds",
        ).fetchSemanticsNode().boundsInRoot
        val control = compose.onNodeWithContentDescription(
            description,
        ).fetchSemanticsNode().boundsInRoot
        assertTrue(
            "$description should not overlap the live camera preview: control=$control " +
                "preview=$preview",
            control.right <= preview.left || control.left >= preview.right ||
                control.bottom <= preview.top || control.top >= preview.bottom,
        )
    }

    private fun assertWithinRoot(tag: String, rootTag: String) {
        val root = compose.onNodeWithTag(rootTag).fetchSemanticsNode().boundsInRoot
        val bounds = compose.onNodeWithTag(tag).fetchSemanticsNode().boundsInRoot
        assertTrue("$tag should fit horizontally: $bounds root=$root", bounds.left >= root.left)
        assertTrue("$tag should fit vertically: $bounds root=$root", bounds.top >= root.top)
        assertTrue("$tag should fit horizontally: $bounds root=$root", bounds.right <= root.right)
        assertTrue("$tag should fit vertically: $bounds root=$root", bounds.bottom <= root.bottom)
    }

    private fun assertWithinRootContentDescription(description: String, rootTag: String) {
        val root = compose.onNodeWithTag(rootTag).fetchSemanticsNode().boundsInRoot
        val bounds = compose.onNodeWithContentDescription(
            description,
        ).fetchSemanticsNode().boundsInRoot
        assertTrue(
            "$description should fit horizontally: $bounds root=$root",
            bounds.left >= root.left,
        )
        assertTrue("$description should fit vertically: $bounds root=$root", bounds.top >= root.top)
        assertTrue(
            "$description should fit horizontally: $bounds root=$root",
            bounds.right <= root.right,
        )
        assertTrue(
            "$description should fit vertically: $bounds root=$root",
            bounds.bottom <= root.bottom,
        )
    }

    @Test
    fun failedVoiceOnlySetupAllowsOnlyDiscardingTheEmptyDraft() {
        var discards = 0
        compose.setContent {
            PandaryTheme {
                FullScreenCaptureSession(
                    mode = CaptureMode.Speak,
                    currentLocation = null,
                    processingTiming = CaptureProcessingTiming.Now,
                    quantity = null,
                    queueCount = 0,
                    hasCameraPermission = true,
                    isTakingPhoto = false,
                    recordingSeconds = 0,
                    isRecording = false,
                    voiceOnlySetupFailed = true,
                    acknowledgedDraft = sampleDraft(CapturePersistenceState.Draft),
                    notice = null,
                    torchState = CameraTorchState(),
                    cameraContent = { Box(Modifier.fillMaxSize()) },
                    onClose = {},
                    onOpenSettings = {},
                    onOpenQueue = {},
                    onRequestCameraPermission = {},
                    onToggleFlash = {},
                    onPrimaryAction = {},
                    onDiscard = { discards += 1 },
                )
            }
        }

        compose.onNodeWithText("Discard item").performClick()
        compose.onNodeWithText("+ Photo").assertDoesNotExist()
        compose.onNodeWithContentDescription("Start next item").assertDoesNotExist()
        compose.runOnIdle { assertEquals(1, discards) }
    }

    private fun sampleDraft(
        persistenceState: CapturePersistenceState = CapturePersistenceState.Finalized,
    ) = CaptureRecord(
        id = "draft",
        locationId = "place",
        locationBreadcrumb = "Place",
        mode = CaptureMode.Snap,
        title = "Draft photo",
        textNote = null,
        photoPaths = listOf("/files/draft.jpg"),
        audioPath = null,
        quantity = null,
        createdAt = 1L,
        syncState = SyncState.Pending,
        persistenceState = persistenceState,
    )
}
