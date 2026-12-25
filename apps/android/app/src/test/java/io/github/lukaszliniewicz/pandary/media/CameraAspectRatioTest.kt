package io.github.lukaszliniewicz.pandary.media

import android.view.Surface
import androidx.camera.core.resolutionselector.ResolutionSelector
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class CameraAspectRatioTest {
    @Test
    fun everyCompatibilityRatioRequestIsEnforcedToFourThreeForNewSessions() {
        CameraAspectRatio.entries.forEach { requested ->
            assertEquals(CameraAspectRatio.FourThree, enforcedCaptureAspectRatio(requested))
        }
    }

    @Test
    fun captureSourcePreferencesMapToTheSupportedCameraXShapes() {
        assertEquals(
            CameraCaptureSourceRatio.FourThree,
            CameraAspectRatio.FourThree.preferredCaptureSource,
        )
        assertEquals(
            CameraCaptureSourceRatio.FourThree,
            CameraAspectRatio.Square.preferredCaptureSource,
        )
        assertEquals(
            CameraCaptureSourceRatio.Wide,
            CameraAspectRatio.Wide.preferredCaptureSource,
        )
    }

    @Test
    fun outputRatiosMatchTheSessionContract() {
        assertEquals(CameraOutputRatio(4, 3), CameraAspectRatio.FourThree.savedOutputRatio)
        assertEquals(CameraOutputRatio(1, 1), CameraAspectRatio.Square.savedOutputRatio)
        assertEquals(CameraOutputRatio(16, 9), CameraAspectRatio.Wide.savedOutputRatio)
    }

    @Test
    fun squareCropOfFourThreeSourceProducesASquareSavedImage() {
        val crop = CameraAspectRatio.Square.savedOutputRatio.centeredCropBounds(
            sourceWidth = 4_000,
            sourceHeight = 3_000,
        )

        assertEquals(500, crop.left)
        assertEquals(500, 4_000 - crop.right)
        assertEquals(3_000, crop.width)
        assertEquals(3_000, crop.height)
    }

    @Test
    fun wideCropOfPortraitSourcePreservesTheRequestedOutputAspect() {
        val crop = CameraAspectRatio.Wide.savedOutputRatio.centeredCropBounds(
            sourceWidth = 2_880,
            sourceHeight = 3_840,
        )

        assertEquals(2_880, crop.width)
        assertEquals(1_620, crop.height)
        assertEquals(1_110, crop.top)
        assertEquals(1_110, 3_840 - crop.bottom)
    }

    @Test
    fun portraitNaturalPhoneUsesOnePortraitOrientedRatioForViewportAndPreview() {
        val naturalOrientation = naturalDisplayOrientation(
            windowOrientation = CameraDisplayOrientation.Portrait,
            displayRotation = Surface.ROTATION_0,
        )
        val fourThreeRatio = CameraAspectRatio.FourThree.orientedOutputRatio(
            naturalOrientation,
            Surface.ROTATION_0,
        )
        val squareRatio = CameraAspectRatio.Square.orientedOutputRatio(
            naturalOrientation,
            Surface.ROTATION_0,
        )
        val wideRatio = CameraAspectRatio.Wide.orientedOutputRatio(
            naturalOrientation,
            Surface.ROTATION_0,
        )
        val fourThree = fourThreeRatio.centeredPreviewContainerBounds(1_080, 1_920)
        val square = squareRatio.centeredPreviewContainerBounds(1_080, 1_920)
        val wide = wideRatio.centeredPreviewContainerBounds(1_080, 1_920)

        // These exact ratios are passed to the ViewPort, then used unchanged by PreviewView.
        assertEquals(CameraOutputRatio(3, 4), fourThreeRatio)
        assertEquals(CameraOutputRatio(1, 1), squareRatio)
        assertEquals(CameraOutputRatio(9, 16), wideRatio)
        assertContainerRatio(fourThree, 3f / 4f)
        assertContainerRatio(square, 1f)
        assertContainerRatio(wide, 9f / 16f)
        assertEquals(240f, fourThree.top, 0.01f)
        assertEquals(420f, square.top, 0.01f)
        assertEquals(0f, wide.top, 0.01f)
        assertEquals(1_440f, fourThree.height, 0.01f)
        assertEquals(1_920f, wide.height, 0.01f)
        assertTrue(square.height < fourThree.height)
        assertTrue(fourThree.height < wide.height)
    }

    @Test
    fun landscapeTargetOnPortraitNaturalPhoneUsesLandscapeOrientedRatios() {
        val naturalOrientation = naturalDisplayOrientation(
            windowOrientation = CameraDisplayOrientation.Landscape,
            displayRotation = Surface.ROTATION_90,
        )
        val fourThreeRatio = CameraAspectRatio.FourThree.orientedOutputRatio(
            naturalOrientation,
            Surface.ROTATION_90,
        )
        val squareRatio = CameraAspectRatio.Square.orientedOutputRatio(
            naturalOrientation,
            Surface.ROTATION_90,
        )
        val wideRatio = CameraAspectRatio.Wide.orientedOutputRatio(
            naturalOrientation,
            Surface.ROTATION_90,
        )
        val fourThree = fourThreeRatio.centeredPreviewContainerBounds(1_920, 1_080)
        val square = squareRatio.centeredPreviewContainerBounds(1_920, 1_080)
        val wide = wideRatio.centeredPreviewContainerBounds(1_920, 1_080)

        assertEquals(CameraOutputRatio(4, 3), fourThreeRatio)
        assertEquals(CameraOutputRatio(1, 1), squareRatio)
        assertEquals(CameraOutputRatio(16, 9), wideRatio)
        assertContainerRatio(fourThree, 4f / 3f)
        assertContainerRatio(square, 1f)
        assertContainerRatio(wide, 16f / 9f)
        assertEquals(240f, fourThree.left, 0.01f)
        assertEquals(420f, square.left, 0.01f)
        assertEquals(0f, wide.left, 0.01f)
        assertTrue(square.width < fourThree.width)
        assertTrue(fourThree.width < wide.width)
    }

    @Test
    fun imageCapturePrefersTheHighestCompatibleStillResolutionForEverySavedRatio() {
        CameraAspectRatio.entries.forEach { ratio ->
            assertEquals(
                ResolutionSelector.PREFER_HIGHER_RESOLUTION_OVER_CAPTURE_RATE,
                ratio.imageCaptureResolutionSelector().allowedResolutionMode,
            )
        }
    }

    @Test
    fun zoomRequestsClampAndPreserveAcrossRatioRebindButResetForANewLens() {
        val firstLensMin = 1f
        val firstLensMax = 6f
        val pinchZoom = clampedCameraZoomRatio(2.4f, firstLensMin, firstLensMax)

        assertEquals(2.4f, pinchZoom, 0f)
        assertEquals(2.4f, clampedCameraZoomRatio(pinchZoom, firstLensMin, firstLensMax), 0f)
        assertEquals(1f, nominalCameraZoomRatio(firstLensMin, firstLensMax), 0f)
        assertEquals(6f, clampedCameraZoomRatio(12f, firstLensMin, firstLensMax), 0f)
        assertEquals(1.5f, nominalCameraZoomRatio(1.5f, 4f), 0f)
    }

    @Test
    fun landscapeNaturalDeviceDoesNotTreatRotationZeroAsPortrait() {
        val naturalLandscape = naturalDisplayOrientation(
            windowOrientation = CameraDisplayOrientation.Landscape,
            displayRotation = Surface.ROTATION_0,
        )
        val naturalLandscapeAfterQuarterTurn = naturalDisplayOrientation(
            windowOrientation = CameraDisplayOrientation.Portrait,
            displayRotation = Surface.ROTATION_90,
        )

        assertEquals(CameraDisplayOrientation.Landscape, naturalLandscape)
        assertEquals(CameraDisplayOrientation.Landscape, naturalLandscapeAfterQuarterTurn)
        assertEquals(
            CameraOutputRatio(4, 3),
            CameraAspectRatio.FourThree.orientedOutputRatio(naturalLandscape, Surface.ROTATION_0),
        )
        assertEquals(
            CameraOutputRatio(3, 4),
            CameraAspectRatio.FourThree.orientedOutputRatio(naturalLandscape, Surface.ROTATION_90),
        )
        assertEquals(
            CameraOutputRatio(9, 16),
            CameraAspectRatio.Wide.orientedOutputRatio(naturalLandscape, Surface.ROTATION_90),
        )
    }

    @Test
    fun rotationLockedTargetControlsTheOrientedContractNotTheUnchangedDisplay() {
        val naturalPortrait = naturalDisplayOrientation(
            windowOrientation = CameraDisplayOrientation.Portrait,
            displayRotation = Surface.ROTATION_0,
        )
        val rotationLockedLandscapeRatio = CameraAspectRatio.FourThree.orientedOutputRatio(
            naturalPortrait,
            Surface.ROTATION_90,
        )
        val rotationLockedPortraitRatio = CameraAspectRatio.FourThree.orientedOutputRatio(
            naturalPortrait,
            Surface.ROTATION_0,
        )
        val rotationLockedLandscape = rotationLockedLandscapeRatio.centeredPreviewContainerBounds(
            1_080,
            1_920,
        )
        val rotationLockedPortrait = rotationLockedPortraitRatio.centeredPreviewContainerBounds(
            1_920,
            1_080,
        )

        assertEquals(CameraOutputRatio(4, 3), rotationLockedLandscapeRatio)
        assertEquals(CameraOutputRatio(3, 4), rotationLockedPortraitRatio)
        // A tall multi-window can still host a landscape CameraX ViewPort, and vice versa.
        assertContainerRatio(rotationLockedLandscape, 4f / 3f)
        assertContainerRatio(rotationLockedPortrait, 3f / 4f)
    }

    @Test
    fun recompositionWithAnUnchangedDisplayDoesNotReseedListenerDrivenTargetRotation() {
        assertTrue(shouldSeedCameraTargetRotation(null, Surface.ROTATION_0))
        assertFalse(shouldSeedCameraTargetRotation(Surface.ROTATION_0, Surface.ROTATION_0))
        assertTrue(shouldSeedCameraTargetRotation(Surface.ROTATION_0, Surface.ROTATION_90))
    }

    @Test
    fun firstBindInLandscapeSeedsTheLandscapeFourThreeOutputRatio() {
        val targetRotation = initialCameraTargetRotation(Surface.ROTATION_90)
        val naturalOrientation = naturalDisplayOrientation(
            windowOrientation = CameraDisplayOrientation.Landscape,
            displayRotation = targetRotation,
        )

        assertEquals(Surface.ROTATION_90, targetRotation)
        assertEquals(
            CameraOutputRatio(4, 3),
            CameraAspectRatio.FourThree.orientedOutputRatio(naturalOrientation, targetRotation),
        )
    }

    @Test
    fun queuedZoomSurvivesTemporaryPreviewDisposalButNewSessionResetsIt() {
        val zoomed = CameraZoomRequestState().queue(2.4f)
        val previewDisposed = zoomed.invalidate()
        val rebound = previewDisposed.begin(previewDisposed.requestedRatio)
        val nextSession = rebound.queue(1f)

        assertEquals(2.4f, previewDisposed.requestedRatio, 0f)
        assertEquals(2.4f, rebound.requestedRatio, 0f)
        assertTrue(rebound.isApplying)
        assertEquals(1f, nextSession.requestedRatio, 0f)
        assertFalse(nextSession.isApplying)
    }

    @Test
    fun onlyTheLatestFailedZoomRequestReconcilesCameraState() {
        val first = CameraZoomRequestState().begin(2f)
        val second = first.begin(3f)
        val staleFailure = second.resolve(
            requestGeneration = first.generation,
            succeeded = false,
            reconciledRatio = 1f,
        )
        val latestFailure = second.resolve(
            requestGeneration = second.generation,
            succeeded = false,
            reconciledRatio = 1.5f,
        )

        assertEquals(second, staleFailure)
        assertEquals(1.5f, latestFailure.requestedRatio, 0f)
        assertFalse(latestFailure.isApplying)
        assertTrue(latestFailure.statusMessage?.contains("could not be changed") == true)
    }

    @Test
    fun anAlreadySatisfiedZoomRequestSettlesWithoutKeepingAFalseFailure() {
        val failed = CameraZoomRequestState(
            requestedRatio = 1f,
            statusMessage = "Camera zoom could not be changed.",
        )
        val settled = failed.settle(1f)

        assertEquals(1f, settled.requestedRatio, 0f)
        assertFalse(settled.isApplying)
        assertEquals(null, settled.statusMessage)
        assertTrue(settled.generation > failed.generation)
    }

    private fun assertContainerRatio(bounds: CameraPreviewContainerBounds, expectedRatio: Float) {
        assertEquals(expectedRatio, bounds.width / bounds.height, 0.001f)
        assertTrue(bounds.left >= 0f)
        assertTrue(bounds.top >= 0f)
    }
}
