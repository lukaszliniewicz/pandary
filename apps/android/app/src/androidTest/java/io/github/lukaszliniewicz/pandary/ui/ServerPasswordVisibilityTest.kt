package io.github.lukaszliniewicz.pandary.ui

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.performClick
import io.github.lukaszliniewicz.pandary.ui.screens.ServerPasswordChangeDialog
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryTheme
import org.junit.Rule
import org.junit.Test

class ServerPasswordVisibilityTest {
    @get:Rule
    val compose = createComposeRule()

    @Test
    fun eachPasswordCanBeRevealedWithoutRevealingTheOthers() {
        compose.setContent {
            PandaryTheme {
                ServerPasswordChangeDialog(onDismiss = {}, onChange = { _, _ -> })
            }
        }

        compose.onNodeWithContentDescription("Show temporary password").performClick()

        compose.onNodeWithContentDescription("Hide temporary password").assertIsDisplayed()
        compose.onNodeWithContentDescription("Show new password").assertIsDisplayed()
        compose.onNodeWithContentDescription("Show password confirmation").assertIsDisplayed()
    }
}
