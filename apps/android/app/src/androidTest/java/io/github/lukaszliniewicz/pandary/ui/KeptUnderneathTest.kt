package io.github.lukaszliniewicz.pandary.ui

import androidx.compose.foundation.layout.Column
import androidx.compose.material3.Text
import androidx.compose.material3.TextField
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertTextContains
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performTextInput
import io.github.lukaszliniewicz.pandary.ui.components.KeptUnderneath
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryTheme
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test

class KeptUnderneathTest {
    @get:Rule
    val compose = createComposeRule()

    @Test
    fun aHiddenPageKeepsItsStateButCannotBeReadOrTyped() {
        var visible by mutableStateOf(true)
        var built = 0
        var focused = false
        compose.setContent {
            PandaryTheme {
                KeptUnderneath(visible) {
                    // Not saveable, so it survives only if the page is never torn down.
                    var typed by remember { mutableStateOf("") }
                    DisposableEffect(Unit) {
                        built += 1
                        onDispose {}
                    }
                    Column {
                        TextField(
                            value = typed,
                            onValueChange = { typed = it },
                            modifier = Modifier
                                .testTag("field")
                                .onFocusChanged { focused = it.isFocused },
                        )
                    }
                }
                if (!visible) Text("Record")
            }
        }
        compose.onNodeWithTag("field").performTextInput("wrench")
        compose.runOnIdle { assertTrue(focused) }

        compose.runOnIdle { visible = false }
        compose.onNodeWithText("Record").assertIsDisplayed()
        compose.onNodeWithTag("field").assertDoesNotExist()
        compose.runOnIdle { assertFalse("the keyboard would stay open", focused) }

        compose.runOnIdle { visible = true }
        compose.onNodeWithTag("field").assertIsDisplayed().assertTextContains("wrench")
        compose.runOnIdle { assertEquals(1, built) }
    }

    @Test
    fun aPageThatWasNeverVisibleIsNotBuilt() {
        var visible by mutableStateOf(false)
        var built = 0
        compose.setContent {
            KeptUnderneath(visible) {
                DisposableEffect(Unit) {
                    built += 1
                    onDispose {}
                }
            }
        }

        compose.runOnIdle { assertEquals(0, built) }
        compose.runOnIdle { visible = true }
        compose.runOnIdle { assertEquals(1, built) }
    }
}
