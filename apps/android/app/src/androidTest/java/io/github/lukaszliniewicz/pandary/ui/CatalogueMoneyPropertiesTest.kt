package io.github.lukaszliniewicz.pandary.ui

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.assertTextContains
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextReplacement
import io.github.lukaszliniewicz.pandary.domain.AttributeDefinition
import io.github.lukaszliniewicz.pandary.domain.CatalogueAttributeValue
import io.github.lukaszliniewicz.pandary.ui.screens.AttributePropertiesCard
import io.github.lukaszliniewicz.pandary.ui.screens.AttributePropertyEditDialog
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryTheme
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test

class CatalogueMoneyPropertiesTest {
    @Before
    fun keepDisposableWindowAwake() {
        keepAuditActivityAwake()
    }

    @get:Rule
    val compose = createComposeRule()

    @Test
    fun aRecordedUnitIsKeptWhenThePropertyOffersNoChoice() {
        var saved: Pair<JsonElement, String?>? = null
        compose.setContent {
            PandaryTheme {
                AttributePropertyEditDialog(
                    definition = definition("weight").copy(
                        valueType = "number",
                        valueSchema = JsonObject(emptyMap()),
                    ),
                    currentValue =
                        CatalogueAttributeValue("weight", "Weight", JsonPrimitive(5), "kg"),
                    onDismiss = {},
                    onSet = { value, unit -> saved = value to unit },
                    onClear = {},
                )
            }
        }
        compose.onNodeWithTag("catalogue-property-value").performTextReplacement("6")
        compose.onNodeWithTag("catalogue-property-save").performClick()
        assertEquals("6" to "kg", saved?.let { (value, unit) -> value.toString() to unit })
    }

    @Test
    fun resaleEditorRequiresCurrencyAndSavesExactAmountWithEstimateBasis() {
        var saved: JsonElement? = null
        compose.setContent {
            PandaryTheme {
                AttributePropertyEditDialog(
                    definition = definition("resale_value"),
                    currentValue = null,
                    onDismiss = {},
                    onSet = { value, _ -> saved = value },
                    onClear = {},
                )
            }
        }
        compose.onNodeWithTag("catalogue-property-save").assertIsNotEnabled()
        compose.onNodeWithTag("catalogue-money-validation").assertDoesNotExist()
        compose.onNodeWithTag("catalogue-money-amount").performTextReplacement("123456789012.1234")
        compose.onNodeWithTag("catalogue-property-save").assertIsNotEnabled()
        compose.onNodeWithTag("catalogue-money-validation").assertTextContains(
            "Enter a three-letter currency code",
            substring = true,
        )
        compose.onNodeWithTag("catalogue-money-currency").performTextReplacement("pln")
        compose.onNodeWithTag("catalogue-money-amount").assertTextContains("123456789012.1234")
        compose.onNodeWithTag("catalogue-money-currency").assertTextContains("PLN")
        compose.onNodeWithTag("catalogue-property-save").assertIsEnabled()
        compose.onNodeWithTag("catalogue-money-validation").assertDoesNotExist()
        compose.onNodeWithTag("catalogue-money-basis").performScrollTo().performClick()
        compose.onNodeWithTag("catalogue-money-basis-estimate").performClick()
        compose.onNodeWithTag("catalogue-money-basis").assertTextContains("Estimate")
        compose.onNodeWithTag(
            "catalogue-money-date",
        ).performScrollTo().performTextReplacement("2026-02-29")
        compose.onNodeWithTag("catalogue-property-save").assertIsNotEnabled()
        compose.onNodeWithTag(
            "catalogue-money-date",
        ).performScrollTo().performTextReplacement("2026-10-10")
        compose.onNodeWithTag("catalogue-money-date").assertTextContains("2026-10-10")
        compose.onNodeWithTag("catalogue-property-save").assertIsEnabled()
        compose.onNodeWithTag("catalogue-money-notes").performScrollTo()
            .performTextReplacement("Approximate, used condition.")
        compose.onNodeWithTag("catalogue-property-save").assertIsEnabled()
        saveVisualEvidence(
            "resale-value-editor",
            compose.onNodeWithTag("catalogue-property-dialog"),
        )
        compose.onNodeWithTag("catalogue-property-save").performClick()
        compose.runOnIdle {
            assertEquals(
                Json.parseToJsonElement(
                    """{"amount":"123456789012.1234","currency":"PLN","basis":"estimate",
                      "as_of":"2026-10-10","notes":"Approximate, used condition."}""",
                ),
                saved,
            )
        }
    }

    @Test
    fun purchaseEditorPreservesZeroAndOffersAnExplicitClear() {
        var cleared = false
        val value = Json.parseToJsonElement(
            """{"amount":"0.00","currency":"EUR","basis":"user_provided"}""",
        )
        compose.setContent {
            PandaryTheme {
                AttributePropertyEditDialog(
                    definition = definition("purchase_price"),
                    currentValue = CatalogueAttributeValue(
                        "purchase_price",
                        "Purchase price",
                        value,
                    ),
                    onDismiss = {},
                    onSet = { _, _ -> },
                    onClear = { cleared = true },
                )
            }
        }
        compose.onNodeWithTag("catalogue-property-save").assertIsEnabled()
        compose.onNodeWithTag("catalogue-money-basis").performScrollTo().performClick()
        compose.onNodeWithTag("catalogue-money-basis-estimate").assertDoesNotExist()
        compose.onNodeWithTag("catalogue-money-basis-evidence").performClick()
        compose.onNodeWithTag("catalogue-property-clear").performClick()
        compose.runOnIdle { assertTrue(cleared) }
    }

    @Test
    fun acceptedResaleKeepsItsEstimateLabelInProperties() {
        val value = Json.parseToJsonElement(
            """{"amount":"75.00","currency":"PLN","basis":"estimate","as_of":"2026-10-10"}""",
        )
        compose.setContent {
            PandaryTheme {
                AttributePropertiesCard(
                    definitions = listOf(definition("resale_value")),
                    values = listOf(CatalogueAttributeValue("resale_value", "Resale value", value)),
                    pendingMutation = null,
                    canEdit = true,
                    onEdit = {},
                )
            }
        }
        compose.onNodeWithText("75.00 PLN · Estimate · 2026-10-10").assertIsDisplayed()
        saveVisualEvidence("resale-value-property", compose.onRoot())
    }

    private fun definition(key: String) = AttributeDefinition(
        id = "definition-$key", stableKey = key, revision = 1,
        displayName = if (key == "resale_value") "Resale value" else "Purchase price",
        valueType = "json",
        valueSchema = Json.parseToJsonElement(
            """{"type":"object","required":["amount","currency","basis"],
              "properties":{"amount":{"type":"string"},"currency":{"type":"string"},
              "basis":{"type":"string"}}}""",
        ) as JsonObject,
        facetable = false, searchable = true, displayPriority = 44, searchWeight = 1.0,
        applicableKindKeys = listOf("item", "book", "document"), isSystem = true,
        retiredAt = null, mutationPinSupported = true,
    )
}
