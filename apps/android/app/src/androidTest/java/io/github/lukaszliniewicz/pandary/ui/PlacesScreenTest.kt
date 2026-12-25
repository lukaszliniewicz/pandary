package io.github.lukaszliniewicz.pandary.ui

import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.click
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextReplacement
import androidx.compose.ui.test.performTouchInput
import io.github.lukaszliniewicz.pandary.domain.LocationKind
import io.github.lukaszliniewicz.pandary.domain.LocationNode
import io.github.lukaszliniewicz.pandary.domain.MarkerStrategy
import io.github.lukaszliniewicz.pandary.domain.NewLocationRequest
import io.github.lukaszliniewicz.pandary.domain.NodeKindDefinition
import io.github.lukaszliniewicz.pandary.ui.screens.PlacesScreen
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryTheme
import org.junit.Assert.assertEquals
import org.junit.Before
import org.junit.Rule
import org.junit.Test

class PlacesScreenTest {
    @Before
    fun keepDisposableWindowAwake() {
        keepAuditActivityAwake()
    }

    @get:Rule val compose = createComposeRule()

    @Test
    fun pendingRequestBlocksRepeatedSubmissionAndAllowsAnExplicitRetryAfterFailure() {
        var calls = 0
        var fail: ((String) -> Unit)? = null
        compose.setContent {
            PandaryTheme {
                PlacesScreen(emptyList(), null, {}, { _, _, onError ->
                    calls += 1
                    fail = onError
                })
            }
        }
        openPlace()
        compose.onNodeWithTag("create-place-name").performTextReplacement("Small room")
        compose.onNodeWithTag("create-place-submit").performClick().assertIsNotEnabled()
        compose.onNodeWithTag("create-place-submit").performTouchInput { click() }
        compose.runOnIdle {
            assertEquals(1, calls)
            requireNotNull(fail)("Fixture failure")
        }
        compose.onNodeWithText("Fixture failure").assertIsDisplayed()
        compose.onNodeWithTag("create-place-submit").assertIsEnabled().performClick()
        compose.runOnIdle { assertEquals(2, calls) }
    }

    @Test
    fun completionFromADismissedInstanceDoesNotCloseTheNewDialog() {
        var complete: ((LocationNode) -> Unit)? = null
        compose.setContent {
            PandaryTheme {
                PlacesScreen(emptyList(), null, {}, { _, onCreated, _ -> complete = onCreated })
            }
        }
        openPlace()
        compose.onNodeWithTag("create-place-name").performTextReplacement("First room")
        compose.onNodeWithTag("create-place-submit").performClick()
        compose.onNodeWithText("Cancel").performClick()
        openPlace()
        compose.runOnIdle { requireNotNull(complete)(location()) }
        compose.onNodeWithTag("create-place-dialog").assertIsDisplayed()
        compose.onNodeWithTag("create-place-name").performTextReplacement("Second room")
        compose.onNodeWithTag("create-place-submit").assertIsEnabled()
    }

    @Test
    fun retainedCommandPendingStateBlocksSubmissionInANewDialogInstance() {
        compose.setContent {
            PandaryTheme {
                PlacesScreen(emptyList(), null, {
                }, { _, _, _ -> error("No duplicate admission") }, creatingLocation = true)
            }
        }
        openPlace()
        compose.onNodeWithTag("create-place-name").assertIsNotEnabled()
        compose.onNodeWithTag("create-place-submit").assertIsNotEnabled()
    }

    @Test
    fun configuredAlbumTypeKeepsItsKeyAndPhysicalParent() {
        var captured: NewLocationRequest? = null
        val parent = location()
        compose.setContent {
            PandaryTheme {
                PlacesScreen(
                    listOf(parent),
                    parent,
                    {},
                    { request, _, _ -> captured = request },
                    nodeKinds = listOf(album()),
                )
            }
        }
        compose.onNodeWithTag("add-place").performClick()
        compose.onNodeWithText("Stamp album").assertIsDisplayed()
        compose.onNodeWithTag("create-place-name").performTextReplacement("Album 1")
        compose.onNodeWithTag("create-place-submit").performClick()
        compose.runOnIdle {
            assertEquals("stamp-album", captured?.canonicalKindKey)
            assertEquals(parent.id, captured?.parentId)
            assertEquals(MarkerStrategy.MarkLater, captured?.markerStrategy)
        }
    }

    @Test
    fun retiredSelectedTypeRequiresAnExplicitReplacementBeforeSubmission() {
        val kinds = mutableStateOf(listOf(album()))
        compose.setContent {
            PandaryTheme {
                PlacesScreen(
                    emptyList(),
                    null,
                    {},
                    { _, _, _ -> error("Retired type submitted") },
                    nodeKinds = kinds.value,
                )
            }
        }
        openPlace()
        compose.onNodeWithTag("create-place-name").performTextReplacement("Album 1")
        compose.onNodeWithTag("create-place-submit").assertIsEnabled()
        compose.runOnIdle {
            kinds.value =
                listOf(album().copy(id = "box", key = "box", displayName = "Box"))
        }
        compose.onNodeWithText("Choose an available type").assertIsDisplayed()
        compose.onNodeWithTag("create-place-submit").assertIsNotEnabled()
        compose.onNodeWithTag("place-type-choice").performClick()
        compose.onNodeWithText("Box").performClick()
        compose.onNodeWithTag("create-place-submit").assertIsEnabled()
    }

    private fun album() = NodeKindDefinition(
        "album",
        "stamp-album",
        "Stamp album",
        icon = "book",
        suggestsChildren = true,
        usuallyPortable = true,
    )

    private fun openPlace() {
        compose.onNodeWithTag("add-place").performClick()
    }

    private fun location() = LocationNode(
        id = "fixture-place", parentId = null, name = "First room", kind = LocationKind.Room,
        markerStrategy = MarkerStrategy.MarkLater, shortCode = "Q35", createdAt = 0,
        breadcrumb = "First room", depth = 0, directCaptureCount = 0,
    )
}
