package io.github.lukaszliniewicz.pandary.domain

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class MoneyPropertiesTest {
    @Test
    fun amountAndBasisSurviveValidationAndOfflineJsonRoundTrip() {
        val value = Json.parseToJsonElement(
            """{"amount":"123456789012.1234","currency":"PLN","basis":"estimate",
                "as_of":"2024-02-29","notes":"Approximate, used condition."}""",
        )
        val parsed = parseMobileAttributeInput(definition(), value.toString()).getOrThrow()
        assertEquals(value, parsed)
        val restored = Json.parseToJsonElement(parsed.toString())
        assertEquals(value, validateMobileAttributeValue(definition(), restored).getOrThrow())
        assertTrue(attributeValuesEquivalent(value, restored))
        assertEquals(
            "123456789012.1234 PLN · Estimate · 2024-02-29",
            attributeDisplayValue(restored),
        )
    }

    @Test
    fun zeroIsAValueAndPurchaseCannotBecomeAnEstimate() {
        val value = Json.parseToJsonElement(
            """{"amount":"0.00","currency":"EUR","basis":"user_provided"}""",
        )
        val purchase = definition("purchase_price")
        assertEquals(value, validateMobileAttributeValue(purchase, value).getOrThrow())
        assertEquals("0.00 EUR · User-provided", attributeDisplayValue(value))
        assertTrue(
            parseMobileAttributeInput(
                purchase,
                value.toString().replace("user_provided", "estimate"),
            ).isFailure,
        )
        assertFalse(
            attributeValuesEquivalent(
                value,
                Json.parseToJsonElement(value.toString().replace("0.00", "0")),
            ),
        )
    }

    @Test
    fun malformedValuesAreRejectedBeforeTheyEnterTheOfflineQueue() {
        val invalid = listOf(
            """{"amount":79.99,"currency":"PLN","basis":"estimate"}""",
            """{"amount":"-1","currency":"PLN","basis":"estimate"}""",
            """{"amount":"1e3","currency":"PLN","basis":"estimate"}""",
            """{"amount":"01.50","currency":"PLN","basis":"estimate"}""",
            """{"amount":"1.12345","currency":"PLN","basis":"estimate"}""",
            """{"amount":"1","currency":"pln","basis":"estimate"}""",
            """{"amount":"1","currency":"","basis":"estimate"}""",
            """{"amount":"1","currency":"PLN","basis":["estimate"]}""",
            """{"amount":"1","currency":"PLN","basis":"estimate","as_of":"2026-02-29"}""",
            """{"amount":"1","currency":"PLN","basis":"estimate","as_of":"0000-01-01"}""",
            """{"amount":"1","currency":"PLN","basis":"estimate","extra":true}""",
        )
        invalid.forEach { raw ->
            assertTrue(raw, parseMobileAttributeInput(definition(), raw).isFailure)
            assertTrue(
                raw,
                validateMobileAttributeValue(definition(), Json.parseToJsonElement(raw)).isFailure,
            )
        }
        assertTrue(validateMobileAttributeValue(definition(), JsonPrimitive("79.99 PLN")).isFailure)
    }

    @Test
    fun customPropertiesAndServersWithoutPinsKeepTheirExistingSemantics() {
        val unpinned = definition().copy(mutationPinSupported = false)
        assertFalse(unpinned.supportsMobileEditing)
        assertTrue(parseMobileAttributeInput(unpinned, "{}").isFailure)
        val custom = definition().copy(valueType = "text", valueSchema = buildJsonObject {})
        assertFalse(custom.isMoneyProperty)
        assertEquals(
            JsonPrimitive("Negotiable"),
            parseMobileAttributeInput(custom, "Negotiable").getOrThrow(),
        )
        assertFalse(definition().copy(stableKey = "custom_price").supportsMobileEditing)
    }

    private fun definition(key: String = "resale_value") = AttributeDefinition(
        id = "definition-$key", stableKey = key, revision = 1, displayName = "Resale value",
        valueType = "json",
        valueSchema = Json.parseToJsonElement(
            """{"type":"object","required":["amount","currency","basis"],
              "properties":{"amount":{"type":"string"},"currency":{"type":"string"},
              "basis":{"type":"string"}}}""",
        ) as kotlinx.serialization.json.JsonObject,
        facetable = false, searchable = true, displayPriority = 44, searchWeight = 1.0,
        applicableKindKeys = listOf("item", "book", "document"), isSystem = true,
        retiredAt = null, mutationPinSupported = true,
    )
}
