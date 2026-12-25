package io.github.lukaszliniewicz.pandary.ui

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTextReplacement
import io.github.lukaszliniewicz.pandary.ui.screens.TextNoteDialog
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryTheme
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test

class TextNoteDialogTest {
    @get:Rule
    val compose = createComposeRule()

    @Test
    fun multilineTextRetainsTheStableDialogAndSaveAction() {
        var savedNote: String? = null
        val note = "First useful detail.\nSecond useful detail.\nThird useful detail."
        compose.setContent {
            PandaryTheme {
                TextNoteDialog(
                    hasPhoto = true,
                    onDismiss = {},
                    onSave = { savedNote = it },
                )
            }
        }

        compose.onNodeWithTag("text-note-field").performTextReplacement(note)

        compose.onNodeWithTag("text-note-dialog").assertIsDisplayed()
        compose.onNodeWithText("Keep photo only").assertIsDisplayed()
        compose.onNodeWithText("Save").assertIsEnabled().performClick()
        compose.runOnIdle { assertEquals(note, savedNote) }
    }
}
