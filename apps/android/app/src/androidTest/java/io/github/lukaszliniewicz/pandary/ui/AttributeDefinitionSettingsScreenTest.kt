package io.github.lukaszliniewicz.pandary.ui

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.test.assertCountEquals
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextClearance
import androidx.compose.ui.test.performTextInput
import io.github.lukaszliniewicz.pandary.sync.AttributeDefinitionAdminAccess
import io.github.lukaszliniewicz.pandary.sync.AttributeDefinitionAdminState
import io.github.lukaszliniewicz.pandary.sync.RemoteAttributeDefinition
import io.github.lukaszliniewicz.pandary.sync.RemoteManagedNodeKind
import io.github.lukaszliniewicz.pandary.ui.screens.AttributeDefinitionSettingsScreen
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryTheme
import kotlinx.serialization.json.JsonObject
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test

class AttributeDefinitionSettingsScreenTest {
    @get:Rule
    val compose = createComposeRule()

    @Test
    fun propertiesRouteKeepsCreateDraftAcrossAnOfflineStateAndConfirmsRetirement() {
        var refreshes = 0
        var retireCalls = 0
        var setState: ((AttributeDefinitionAdminState) -> Unit)? = null
        val active = definition()
        val initial = AttributeDefinitionAdminState(
            access = AttributeDefinitionAdminAccess.Allowed,
            definitions = listOf(
                active,
                definition(
                    id = "019ff900-0000-7000-8000-000000000012",
                    revision = 2,
                    retiredAt = "2026-08-13T00:00:00Z",
                ),
            ),
            nodeKinds = listOf(kind()),
        )
        compose.setContent {
            var state by remember { mutableStateOf(initial) }
            setState = { state = it }
            PandaryTheme {
                AttributeDefinitionSettingsScreen(
                    state = state,
                    onRefresh = { refreshes += 1 },
                    onCreate = {},
                    onRevise = { _, _ -> },
                    onRetire = { _, _ -> retireCalls += 1 },
                    onRestore = { _, _ -> },
                )
            }
        }

        compose.onNodeWithTag("properties-add-definition").performClick()
        compose.onNodeWithTag("properties-key-input").performTextInput("finish")
        compose.runOnIdle {
            setState?.invoke(initial.copy(error = "Pandary is temporarily unavailable."))
        }
        compose.onNodeWithText("finish").assertIsDisplayed()
        compose.onNodeWithTag("properties-save-definition").performScrollTo().assertIsDisplayed()

        compose.onNodeWithText("Cancel").performClick()
        compose.onNodeWithText("Retire").performClick()
        compose.onNodeWithText(
            "Existing record values are preserved.",
            substring = true,
        ).assertIsDisplayed()
        compose.onNodeWithTag("properties-confirm-retire").performClick()
        compose.runOnIdle {
            assertEquals(1, retireCalls)
            assertEquals(1, refreshes)
        }
    }

    @Test
    fun memberSeesHonestAdminRequiredCopyWithoutManagementControls() {
        compose.setContent {
            PandaryTheme {
                AttributeDefinitionSettingsScreen(
                    state = AttributeDefinitionAdminState(
                        access = AttributeDefinitionAdminAccess.AdministratorRequired,
                    ),
                    onRefresh = {},
                    onCreate = {},
                    onRevise = { _, _ -> },
                    onRetire = { _, _ -> },
                    onRestore = { _, _ -> },
                )
            }
        }

        compose.onNodeWithText(
            "An owner or administrator manages shared properties.",
            substring = true,
        ).assertIsDisplayed()
        compose.onAllNodesWithTag("properties-add-definition").assertCountEquals(0)
    }

    @Test
    fun conflictRefreshRetainsDraftAndRetargetsExplicitRetryToCurrentSuccessor() {
        val predecessor = definition()
        val initial = AttributeDefinitionAdminState(
            access = AttributeDefinitionAdminAccess.Allowed,
            definitions = listOf(predecessor),
            nodeKinds = listOf(kind()),
        )
        var setState: ((AttributeDefinitionAdminState) -> Unit)? = null
        var retriedId: String? = null
        var retriedRevision: Int? = null
        var retriedName: String? = null
        compose.setContent {
            var state by remember { mutableStateOf(initial) }
            setState = { state = it }
            PandaryTheme {
                AttributeDefinitionSettingsScreen(
                    state = state,
                    onRefresh = {},
                    onCreate = {},
                    onRevise = { id, request ->
                        retriedId = id
                        retriedRevision = request.expectedRevision
                        retriedName = request.displayName
                    },
                    onRetire = { _, _ -> },
                    onRestore = { _, _ -> },
                )
            }
        }

        compose.onNodeWithText("New revision").performClick()
        compose.onNodeWithTag("properties-display-name-input").performTextClearance()
        compose.onNodeWithTag("properties-display-name-input").performTextInput("My retained draft")
        val successor = definition(
            id = "019ff900-0000-7000-8000-000000000015",
            revision = 2,
        ).copy(displayName = "Server successor")
        compose.runOnIdle {
            setState?.invoke(
                initial.copy(
                    definitions = listOf(
                        predecessor.copy(retiredAt = "2026-08-13T00:00:00Z"),
                        successor,
                    ),
                    error = "Pandary changed this property. Review the current revision and retry.",
                ),
            )
        }
        compose.onNodeWithText("My retained draft").assertIsDisplayed()
        compose.onNodeWithTag("properties-save-definition").performScrollTo().performClick()

        compose.runOnIdle {
            assertEquals(successor.id, retriedId)
            assertEquals(2, retriedRevision)
            assertEquals("My retained draft", retriedName)
        }
    }

    @Test
    fun revisingHistoricalDefinitionDropsInvisibleArchivedArchetypeSelection() {
        val historical = definition().copy(applicableKindKeys = listOf("legacy_box"))
        var requestedKinds: List<String>? = null
        compose.setContent {
            PandaryTheme {
                AttributeDefinitionSettingsScreen(
                    state = AttributeDefinitionAdminState(
                        access = AttributeDefinitionAdminAccess.Allowed,
                        definitions = listOf(historical),
                        nodeKinds = listOf(kind()),
                    ),
                    onRefresh = {},
                    onCreate = {},
                    onRevise = { _, request -> requestedKinds = request.applicableKindKeys },
                    onRetire = { _, _ -> },
                    onRestore = { _, _ -> },
                )
            }
        }

        compose.onNodeWithText("New revision").performClick()
        compose.onNodeWithText("Item").performClick()
        compose.onNodeWithTag("properties-save-definition").performScrollTo().performClick()

        compose.runOnIdle { assertEquals(listOf("item"), requestedKinds) }
    }

    private fun definition(
        id: String = "019ff900-0000-7000-8000-000000000011",
        revision: Int = 1,
        retiredAt: String? = null,
    ) = RemoteAttributeDefinition(
        id = id,
        key = "finish",
        revision = revision,
        displayName = "Finish",
        valueType = "text",
        valueSchema = JsonObject(emptyMap()),
        facetable = false,
        searchable = true,
        displayPriority = 0,
        searchWeight = 1.0,
        applicableKindKeys = listOf("item"),
        isSystem = false,
        retiredAt = retiredAt,
        mutationPinSupported = true,
    )

    private fun kind() = RemoteManagedNodeKind(
        id = "019ff900-0000-7000-8000-000000000013",
        key = "item",
        displayName = "Item",
        version = 1,
    )
}
