package io.github.lukaszliniewicz.pandary.ui

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextReplacement
import androidx.compose.ui.unit.Density
import io.github.lukaszliniewicz.pandary.data.search.CatalogueFilterValuesOutcome
import io.github.lukaszliniewicz.pandary.data.search.CatalogueFilterValuesRequest
import io.github.lukaszliniewicz.pandary.data.search.RemoteCatalogueFilterSuggestion
import io.github.lukaszliniewicz.pandary.domain.AttributeDefinition
import io.github.lukaszliniewicz.pandary.domain.CatalogueFilterOperator
import io.github.lukaszliniewicz.pandary.domain.CataloguePropertyFilter
import io.github.lukaszliniewicz.pandary.domain.CatalogueScope
import io.github.lukaszliniewicz.pandary.ui.screens.CataloguePropertyFilters
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryTheme
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Before
import org.junit.Rule
import org.junit.Test

class CataloguePropertyFiltersTest {
    @Before
    fun keepDisposableWindowAwake() {
        keepAuditActivityAwake()
    }

    @get:Rule val compose = createComposeRule()
    private var filters: List<CataloguePropertyFilter> = emptyList()
    private var appliedTag: String? = null

    @Test
    fun autocompletePicksObservedValueAndFacetableDoesNotRequireMobileEditing() {
        showFilters()
        choose("Colour")
        waitForSuggestion("Red")
        compose.onNodeWithText("Red").performScrollTo().performClick()
        apply()
        compose.runOnIdle {
            assertEquals("colour", filters.single().key)
            assertEquals("Red", filters.single().value.content)
        }
        compose.onNodeWithTag("catalogue-applied-colour-eq").performScrollTo().performClick()
        compose.runOnIdle { assertEquals(emptyList<CataloguePropertyFilter>(), filters) }
        compose.onNodeWithTag("catalogue-property-choice").performScrollTo().performClick()
        compose.onNodeWithText("Private detail").assertDoesNotExist()
    }

    @Test
    fun numericRangesAndFalseRemainTypedRatherThanText() {
        showFilters()
        choose("Weight")
        compose.onNodeWithTag("catalogue-filter-operator").performScrollTo().performClick()
        compose.onNodeWithText("At least").performClick()
        compose.onNodeWithTag(
            "catalogue-filter-value",
        ).performScrollTo().performTextReplacement("12.5")
        apply()
        compose.runOnIdle {
            assertEquals(CatalogueFilterOperator.AtLeast, filters.single().operator)
            assertEquals("12.5", filters.single().value.content)
            assertFalse(filters.single().value.isString)
        }
        choose("Available")
        compose.onNodeWithText("No").performScrollTo().performClick()
        apply()
        compose.runOnIdle {
            val value = filters.single { it.key == "available" }.value
            assertEquals("false", value.content)
            assertFalse(value.isString)
        }
    }

    @Test
    fun invalidDatesDoNotApplyAndTagSuggestionsNeedAnExplicitApply() {
        showFilters()
        choose("Issued")
        compose.onNodeWithTag("catalogue-filter-value").performScrollTo()
            .performTextReplacement("2026-02-30")
        apply()
        compose.runOnIdle { assertEquals(emptyList<CataloguePropertyFilter>(), filters) }
        compose.onNodeWithTag("catalogue-filter-value").performScrollTo()
            .performTextReplacement("2026-02-28")
        apply()
        compose.runOnIdle { assertEquals("2026-02-28", filters.single().value.content) }
        waitForSuggestion("Grandpa")
        compose.onNodeWithText("Grandpa").performScrollTo().performClick()
        compose.runOnIdle { assertEquals(null, appliedTag) }
        compose.onNodeWithTag("catalogue-tag-apply").performScrollTo().performClick()
        compose.onNodeWithTag("catalogue-applied-tag").performScrollTo().assertIsDisplayed()
        compose.runOnIdle { assertEquals("Grandpa", appliedTag) }
    }

    @Test
    fun numericFilterDefaultsToThePropertyUnitAndCanChooseAnotherUnit() {
        showFilters()
        choose("Capacity")
        compose.onNodeWithTag("catalogue-filter-unit").performScrollTo().assertIsDisplayed()
        compose.onNodeWithTag("catalogue-filter-unit").performClick()
        compose.onNodeWithText("TB").performClick()
        compose.onNodeWithTag(
            "catalogue-filter-value",
        ).performScrollTo().performTextReplacement("2")
        apply()
        compose.runOnIdle {
            assertEquals("capacity", filters.single().key)
            assertEquals("TB", filters.single().unit)
        }
    }

    @Test
    fun enlargedTextKeepsBothApplyActionsReachable() {
        showFilters(fontScale = 1.7f)
        choose("Available")
        compose.onNodeWithText("Yes").performScrollTo().performClick()
        compose.onNodeWithTag("catalogue-filter-apply").performScrollTo().assertIsDisplayed()
        compose.onNodeWithTag("catalogue-tag-apply").performScrollTo().assertIsDisplayed()
        saveVisualEvidence("filters-enlarged-text", compose.onRoot())
    }

    private fun waitForSuggestion(value: String) {
        compose.waitUntil(timeoutMillis = 5_000) {
            compose.onAllNodesWithText(value).fetchSemanticsNodes().isNotEmpty()
        }
    }

    private fun choose(name: String) {
        compose.onNodeWithTag("catalogue-property-choice").performScrollTo().performClick()
        compose.onNodeWithText(name).performClick()
    }

    private fun apply() {
        compose.onNodeWithTag("catalogue-filter-apply").performScrollTo().performClick()
    }

    private fun showFilters(fontScale: Float = 1f) {
        compose.setContent {
            var currentFilters by remember { mutableStateOf(emptyList<CataloguePropertyFilter>()) }
            var tag by remember { mutableStateOf<String?>(null) }
            var tagDraft by remember(tag) { mutableStateOf(tag.orEmpty()) }
            val density = LocalDensity.current.density
            CompositionLocalProvider(LocalDensity provides Density(density, fontScale)) {
                PandaryTheme {
                    Surface(color = MaterialTheme.colorScheme.background) {
                        Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
                            CataloguePropertyFilters(
                                definitions = listOf(
                                    definition("colour", "Colour", "text"),
                                    definition("weight", "Weight", "number"),
                                    definition("capacity", "Capacity", "number").copy(
                                        valueSchema = JsonObject(
                                            mapOf(
                                                "units" to JsonArray(
                                                    listOf(
                                                        JsonPrimitive("GB"),
                                                        JsonPrimitive("TB"),
                                                    ),
                                                ),
                                                "default_unit" to JsonPrimitive("GB"),
                                            ),
                                        ),
                                    ),
                                    definition("available", "Available", "boolean"),
                                    definition("issued", "Issued", "date"),
                                    definition(
                                        "private",
                                        "Private detail",
                                        "text",
                                    ).copy(facetable = false),
                                ),
                                filters = currentFilters,
                                tag = tag,
                                tagDraft = tagDraft,
                                scope = CatalogueScope.Items,
                                workspaceId = "fixture",
                                authorityKey = "https://fixture.example.test",
                                categoryId = null,
                                collectionId = null,
                                onTagDraft = { tagDraft = it },
                                onFilters = {
                                    currentFilters = it
                                    filters = it
                                },
                                onTag = {
                                    tag = it
                                    appliedTag = it
                                },
                                onValues = ::suggestions,
                            )
                        }
                    }
                }
            }
        }
    }

    private suspend fun suggestions(request: CatalogueFilterValuesRequest, scope: CatalogueScope) =
        CatalogueFilterValuesOutcome(
            suggestions = when {
                request.field == "tag" -> listOf(RemoteCatalogueFilterSuggestion("Grandpa", 4))
                request.key == "colour" -> listOf(RemoteCatalogueFilterSuggestion("Red", 3))
                else -> emptyList()
            },
            hasMore = false,
            fromServer = scope == CatalogueScope.Items,
        )

    private fun definition(key: String, name: String, type: String) = AttributeDefinition(
        id = key, stableKey = key, revision = 1, displayName = name, valueType = type,
        valueSchema = JsonObject(emptyMap()), facetable = true, searchable = true,
        displayPriority = 1, searchWeight = 1.0, applicableKindKeys = listOf("item"),
        isSystem = false, retiredAt = null, mutationPinSupported = false,
    )
}
