package io.github.lukaszliniewicz.pandary.media

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.test.pinch
import androidx.core.content.ContextCompat
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import kotlin.math.abs
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

/**
 * Conditional physical-device gate for Compose pinch input through the real CameraX control.
 *
 * The gesture is instrumentation-injected, not evidence of a human touch. It nevertheless covers
 * the complete preview pointer-input, CameraControl request and observed ZoomState path on the
 * selected device. Ordinary device suites skip it unless the explicit argument is supplied.
 */
@RunWith(AndroidJUnit4::class)
class RealCameraZoomTest {
    @get:Rule
    val compose = createComposeRule()

    @Test
    fun pinchOutChangesThePhysicalCameraZoom() {
        val arguments = InstrumentationRegistry.getArguments()
        assumeTrue(
            "Pass $ENABLE_ARGUMENT=true to run the physical CameraX zoom gate",
            arguments.getString(ENABLE_ARGUMENT).equals("true", ignoreCase = true),
        )

        val context = ApplicationProvider.getApplicationContext<Context>()
        assumeTrue(
            "Grant CAMERA before running the physical CameraX zoom gate",
            ContextCompat.checkSelfPermission(context, Manifest.permission.CAMERA) ==
                PackageManager.PERMISSION_GRANTED,
        )

        var cameraState: CameraCaptureState? = null
        compose.setContent {
            val state = rememberCameraCaptureState()
            cameraState = state
            PandaryCameraPreview(
                state = state,
                modifier = Modifier.fillMaxSize(),
            )
        }
        compose.waitUntil(timeoutMillis = CAMERA_READY_TIMEOUT_MILLIS) {
            cameraState?.diagnostics?.value?.zoom?.let { zoom ->
                zoom.available && zoom.maxRatio > zoom.minRatio
            } == true
        }

        val state = requireNotNull(cameraState)
        val baseline = state.diagnostics.value.zoom.currentRatio
        try {
            compose.onNodeWithTag("camera-live-preview").performTouchInput {
                val horizontalStart = width * 0.10f
                val horizontalEnd = width * 0.35f
                pinch(
                    start0 = center + Offset(-horizontalStart, 0f),
                    end0 = center + Offset(-horizontalEnd, 0f),
                    start1 = center + Offset(horizontalStart, 0f),
                    end1 = center + Offset(horizontalEnd, 0f),
                    durationMillis = PINCH_DURATION_MILLIS,
                )
            }

            compose.waitUntil(timeoutMillis = ZOOM_TIMEOUT_MILLIS) {
                state.diagnostics.value.zoom.let { zoom ->
                    !zoom.isApplying && zoom.currentRatio > baseline + MINIMUM_RATIO_CHANGE
                }
            }
            val observed = state.diagnostics.value.zoom
            assertTrue(
                "Expected no CameraX zoom failure, observed ${observed.statusMessage}",
                observed.statusMessage == null,
            )
            assertTrue(
                "Expected pinch-out to increase zoom from $baseline, observed ${observed.currentRatio}",
                observed.currentRatio > baseline + MINIMUM_RATIO_CHANGE,
            )
        } finally {
            compose.runOnIdle { state.resetZoomToNominal() }
            compose.waitUntil(timeoutMillis = ZOOM_TIMEOUT_MILLIS) {
                state.diagnostics.value.zoom.let { zoom ->
                    !zoom.isApplying && abs(zoom.currentRatio - 1f) <= MINIMUM_RATIO_CHANGE
                }
            }
        }
    }

    private companion object {
        const val ENABLE_ARGUMENT = "pandaryRealCameraZoom"
        const val CAMERA_READY_TIMEOUT_MILLIS = 10_000L
        const val ZOOM_TIMEOUT_MILLIS = 5_000L
        const val PINCH_DURATION_MILLIS = 600L
        const val MINIMUM_RATIO_CHANGE = 0.05f
    }
}
