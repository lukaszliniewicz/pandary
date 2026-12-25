package io.github.lukaszliniewicz.pandary.media

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.core.content.ContextCompat
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

/**
 * Conditional physical-device gate for the CameraX torch path.
 *
 * Ordinary device suites skip this test. Opt in only on an unlocked device whose camera is not in
 * use by another app; the test turns the light on briefly and always requests off in cleanup.
 */
@RunWith(AndroidJUnit4::class)
class RealCameraTorchTest {
    @get:Rule
    val compose = createComposeRule()

    @Test
    fun togglesThePhysicalCameraLight() {
        val arguments = InstrumentationRegistry.getArguments()
        assumeTrue(
            "Pass $ENABLE_ARGUMENT=true to run the physical camera light gate",
            arguments.getString(ENABLE_ARGUMENT).equals("true", ignoreCase = true),
        )

        val context = ApplicationProvider.getApplicationContext<Context>()
        assumeTrue(
            "This device does not report a camera flash unit",
            context.packageManager.hasSystemFeature(PackageManager.FEATURE_CAMERA_FLASH),
        )
        assumeTrue(
            "Grant CAMERA before running the physical camera light gate",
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
            cameraState?.torchState?.value?.available == true
        }

        val state = requireNotNull(cameraState)
        try {
            val enabled = runBlocking(Dispatchers.Main) {
                state.setTorchEnabled(true).getOrThrow()
            }
            assertTrue(enabled)
            compose.waitUntil(timeoutMillis = TORCH_TIMEOUT_MILLIS) {
                state.torchState.value.enabled
            }

            val disabled = runBlocking(Dispatchers.Main) {
                state.setTorchEnabled(false).getOrThrow()
            }
            assertFalse(disabled)
            compose.waitUntil(timeoutMillis = TORCH_TIMEOUT_MILLIS) {
                !state.torchState.value.enabled
            }
        } finally {
            runBlocking(Dispatchers.Main) {
                if (state.torchState.value.available) state.setTorchEnabled(false)
            }
        }
    }

    private companion object {
        const val ENABLE_ARGUMENT = "pandaryRealCameraTorch"
        const val CAMERA_READY_TIMEOUT_MILLIS = 10_000L
        const val TORCH_TIMEOUT_MILLIS = 5_000L
    }
}
