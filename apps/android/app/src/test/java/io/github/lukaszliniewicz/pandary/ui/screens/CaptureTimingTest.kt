package io.github.lukaszliniewicz.pandary.ui.screens

import io.github.lukaszliniewicz.pandary.data.captureProcessingIntent
import io.github.lukaszliniewicz.pandary.domain.CaptureDraft
import io.github.lukaszliniewicz.pandary.domain.CaptureMode
import io.github.lukaszliniewicz.pandary.domain.CaptureProcessingTiming
import org.junit.Assert.assertEquals
import org.junit.Test

class CaptureTimingTest {
    @Test
    fun captureDraftDefaultsToNowForExistingCallers() {
        val draft = CaptureDraft(
            id = "capture",
            locationId = "location",
            mode = CaptureMode.Write,
            textNote = "Existing caller",
        )

        assertEquals(CaptureProcessingTiming.Now, draft.processingTiming)
        assertEquals("default", captureProcessingIntent(draft))
    }

    @Test
    fun laterTimingIsIndependentFromEveryEvidenceMode() {
        CaptureMode.entries.forEach { mode ->
            val draft = captureDraftForSave(
                captureId = "capture-${mode.name}",
                locationId = "location",
                mode = mode,
                processingTiming = CaptureProcessingTiming.Later,
            )

            assertEquals(mode, draft.mode)
            assertEquals(CaptureProcessingTiming.Later, draft.processingTiming)
            assertEquals("none", captureProcessingIntent(draft))
        }
    }

    @Test
    fun fallbackAndMultiStepSavePathsKeepTheirSnapshottedTiming() {
        val photoOnlyFallback = captureDraftForSave(
            captureId = "fallback",
            locationId = "location",
            mode = CaptureMode.Snap,
            processingTiming = CaptureProcessingTiming.Later,
            photoPaths = listOf("/captures/fallback.jpg"),
        )
        val textCapture = captureDraftForSave(
            captureId = "text",
            locationId = "location",
            mode = CaptureMode.SnapAndWrite,
            processingTiming = CaptureProcessingTiming.Later,
            textNote = "Classify after I check it",
            photoPaths = listOf("/captures/text.jpg"),
        )
        val audioCapture = captureDraftForSave(
            captureId = "audio",
            locationId = "location",
            mode = CaptureMode.SnapAndSpeak,
            processingTiming = CaptureProcessingTiming.Now,
            audioPath = "/captures/audio.m4a",
            photoPaths = listOf("/captures/audio.jpg"),
        )
        val tossCapture = captureDraftForSave(
            captureId = "toss",
            locationId = "location",
            mode = CaptureMode.SnapAndSpeak,
            processingTiming = CaptureProcessingTiming.Later,
            audioPath = "/captures/toss.m4a",
            photoPaths = listOf("/captures/toss.jpg"),
        )

        assertEquals(CaptureMode.Snap, photoOnlyFallback.mode)
        assertEquals(CaptureProcessingTiming.Later, photoOnlyFallback.processingTiming)
        assertEquals(CaptureProcessingTiming.Later, textCapture.processingTiming)
        assertEquals(CaptureProcessingTiming.Now, audioCapture.processingTiming)
        assertEquals(CaptureProcessingTiming.Later, tossCapture.processingTiming)
    }
}
