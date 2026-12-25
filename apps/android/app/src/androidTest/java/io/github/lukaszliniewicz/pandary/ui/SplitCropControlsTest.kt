package io.github.lukaszliniewicz.pandary.ui

import androidx.compose.foundation.ScrollState
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.test.assertTextContains
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.performTextClearance
import androidx.compose.ui.test.performTextInput
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.domain.SplitCropGeometry
import io.github.lukaszliniewicz.pandary.ui.screens.CropAxisControl
import io.github.lukaszliniewicz.pandary.ui.screens.CropCanvas
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryTheme
import java.math.BigDecimal
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test

class SplitCropControlsTest {
    @get:Rule
    val compose = createComposeRule()

    @Test
    fun aPercentageCanBeClearedAndRetypedWithADecimalPoint() {
        var value by mutableStateOf(BigDecimal("0.4"))
        compose.setContent {
            PandaryTheme {
                CropAxisControl("Left", "x", value, BigDecimal.ZERO, BigDecimal.ONE) { value = it }
            }
        }
        val field = compose.onNodeWithTag("split-crop-percent-x")

        field.performTextClearance()
        compose.runOnIdle { assertEquals(0, BigDecimal("0.4").compareTo(value)) }
        field.performTextInput("12.")
        field.assertTextContains("12.")
        field.performTextInput("5")
        compose.runOnIdle { assertEquals(0, BigDecimal("0.125").compareTo(value)) }

        // A change from the slider or the picture replaces what was typed.
        compose.runOnIdle { value = BigDecimal("0.3") }
        field.assertTextContains("30")
    }

    @Test
    fun draggingOutsideTheCropScrollsThePageAndLeavesTheCropAlone() {
        val whole = SplitCropGeometry.rect(
            BigDecimal("0.4"),
            BigDecimal("0.4"),
            BigDecimal("0.2"),
            BigDecimal("0.2"),
        )
        var rect by mutableStateOf(whole)
        val scroll = ScrollState(0)
        compose.setContent {
            PandaryTheme {
                Column(Modifier.verticalScroll(scroll)) {
                    CropCanvas(
                        bitmap = ImageBitmap(400, 400),
                        rect = rect,
                        onRectChange = { rect = it },
                        modifier = Modifier.fillMaxWidth().height(400.dp).testTag("canvas"),
                    )
                    Spacer(Modifier.height(1_200.dp))
                }
            }
        }

        compose.onNodeWithTag("canvas").performTouchInput {
            down(Offset(width * 0.5f, height * 0.95f))
            repeat(8) { moveBy(Offset(0f, -height * 0.05f)) }
            up()
        }

        compose.runOnIdle {
            assertTrue("the page did not scroll", scroll.value > 0)
            assertEquals(whole, rect)
        }
    }
}
