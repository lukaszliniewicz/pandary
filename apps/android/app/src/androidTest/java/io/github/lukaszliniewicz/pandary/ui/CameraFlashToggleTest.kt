package io.github.lukaszliniewicz.pandary.ui

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.performClick
import io.github.lukaszliniewicz.pandary.media.CameraTorchState
import io.github.lukaszliniewicz.pandary.ui.screens.CameraFlashToggle
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryTheme
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test

class CameraFlashToggleTest {
    @get:Rule
    val compose = createComposeRule()

    @Test
    fun toggleAppearsOnlyForFlashHardwareAndTracksAsyncState() {
        var state by mutableStateOf(CameraTorchState())
        var toggles = 0
        compose.setContent {
            PandaryTheme {
                CameraFlashToggle(
                    torchState = state,
                    interactionEnabled = true,
                    onToggle = {
                        toggles += 1
                        state = state.copy(enabled = !state.enabled)
                    },
                )
            }
        }

        compose.onNodeWithTag("camera-flash-toggle").assertDoesNotExist()
        compose.runOnUiThread { state = CameraTorchState(available = true) }
        compose.onNodeWithTag("camera-flash-toggle").assertIsEnabled().performClick()
        compose.onNodeWithContentDescription("Turn camera light off").assertIsEnabled()
        assertEquals(1, toggles)

        compose.runOnUiThread { state = state.copy(busy = true) }
        compose.onNodeWithTag("camera-flash-toggle").assertIsNotEnabled()
    }
}
