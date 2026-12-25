package io.github.lukaszliniewicz.pandary.ui

import androidx.compose.ui.test.junit4.StateRestorationTester
import androidx.compose.ui.test.junit4.v2.createComposeRule
import io.github.lukaszliniewicz.pandary.domain.CaptureProcessingTiming
import io.github.lukaszliniewicz.pandary.ui.screens.CaptureScreenState
import io.github.lukaszliniewicz.pandary.ui.screens.CaptureSessionPhase
import io.github.lukaszliniewicz.pandary.ui.screens.RequestedCaptureAction
import io.github.lukaszliniewicz.pandary.ui.screens.rememberCaptureScreenState
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test

class CaptureScreenStateRestorationTest {
    @get:Rule val compose = createComposeRule()

    @Test
    fun restorationKeepsControlsAndAnInterruptionMarkerWithoutReplayingLiveCommands() {
        val restoration = StateRestorationTester(compose)
        lateinit var state: CaptureScreenState
        restoration.setContent { state = rememberCaptureScreenState(activeDraft = null) }
        compose.runOnIdle {
            state.processingTiming.value = CaptureProcessingTiming.Later
            state.quantity.value = 8
            state.quickVoiceEnabled.value = true
            state.quickVoiceDraftId.value = "in-flight-quick-item"
            state.showCameraSession.value = true
            state.capturePhase.value = CaptureSessionPhase.Recording
            state.requestedCaptureAction.value = RequestedCaptureAction.StartVoice
            state.captureRequest.intValue = 4
            state.isTakingPhoto.value = true
            state.persistingDraftId.value = "in-flight-draft"
            state.finalizingDraftId.value = "in-flight-draft"
            state.permissionRevision.intValue = 2
            state.recordingStartedAt.longValue = 1000L
            state.recordingSeconds.intValue = 10
        }

        restoration.emulateSavedInstanceStateRestore()

        compose.runOnIdle {
            assertEquals(CaptureProcessingTiming.Later, state.processingTiming.value)
            assertEquals(8, state.quantity.value)
            assertTrue(state.quickVoiceEnabled.value)
            assertNull(state.quickVoiceDraftId.value)
            assertTrue(state.showCameraSession.value)
            assertEquals(CaptureSessionPhase.Recording, state.capturePhase.value)
            assertEquals(RequestedCaptureAction.StartVoice, state.requestedCaptureAction.value)
            assertEquals(0, state.captureRequest.intValue)
            assertFalse(state.isTakingPhoto.value)
            assertNull(state.persistingDraftId.value)
            assertNull(state.finalizingDraftId.value)
            assertNull(state.recordingVoiceAttempt.value)
            assertEquals(0, state.permissionRevision.intValue)
            assertEquals(0L, state.recordingStartedAt.longValue)
            assertEquals(0, state.recordingSeconds.intValue)
        }
    }
}
