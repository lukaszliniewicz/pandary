package io.github.lukaszliniewicz.pandary.domain

import java.math.BigDecimal
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class AttributePropertiesTest {
    @Test
    fun numberHonoursWholeNumberAndBoundsWithoutConvertingToText() {
        val definition = definition(
            type = "number",
            schema = buildJsonObject {
                put("integer", true)
                put("minimum", 1)
                put("maximum", 12)
            },
        )

        assertEquals("7", parseMobileAttributeInput(definition, " 7 ").getOrThrow().toString())
        assertTrue(parseMobileAttributeInput(definition, "7.5").isFailure)
        assertTrue(parseMobileAttributeInput(definition, "13").isFailure)
    }

    @Test
    fun aNumberOffersItsUnitsAndShowsTheOneItHas() {
        val definition = definition(
            type = "number",
            schema = buildJsonObject {
                putJsonArray("units") {
                    add(JsonPrimitive("weeks"))
                    add(JsonPrimitive("months"))
                }
                put("default_unit", "months")
            },
        )

        assertEquals(listOf("weeks", "months"), definition.units)
        assertEquals("months", definition.defaultUnit)
        assertEquals(emptyList<String>(), definition("number").units)
        assertEquals(
            "2 weeks",
            CatalogueAttributeValue("service", "Service", JsonPrimitive(2), "weeks").displayText,
        )
    }

    @Test
    fun enumDateBooleanAndTextUseTheirExactServerPrimitives() {
        val enumDefinition = definition(
            type = "enum",
            schema = buildJsonObject {
                putJsonArray("enum") {
                    add(JsonPrimitive("red"))
                    add(JsonPrimitive("blue"))
                }
            },
        )
        assertEquals(
            JsonPrimitive("red"),
            parseMobileAttributeInput(enumDefinition, "red").getOrThrow(),
        )
        assertTrue(parseMobileAttributeInput(enumDefinition, "green").isFailure)
        assertEquals(
            JsonPrimitive("2026-08-13"),
            parseMobileAttributeInput(definition("date"), "2026-08-13").getOrThrow(),
        )
        assertTrue(parseMobileAttributeInput(definition("date"), "13/08/2026").isFailure)
        assertEquals(
            JsonPrimitive(true),
            parseMobileAttributeInput(definition("boolean"), "true").getOrThrow(),
        )
        assertFalse(parseMobileAttributeInput(definition("boolean"), "yes").isSuccess)
        assertEquals(
            JsonPrimitive("label-42"),
            parseMobileAttributeInput(definition("identifier"), " label-42 ").getOrThrow(),
        )
    }

    @Test
    fun unsupportedDefinitionsAndJsonNullCannotBecomeMobileSetMutations() {
        val measurement = definition("measurement")
        assertTrue(parseMobileAttributeInput(measurement, "12 mm").isFailure)
        assertTrue(validateMobileAttributeValue(measurement, JsonPrimitive("12 mm")).isFailure)
        assertTrue(validateMobileAttributeValue(definition("text"), JsonNull).isFailure)
        assertFalse(definition("text").copy(mutationPinSupported = false).supportsMobileEditing)
    }

    @Test
    fun replayEqualityTreatsJsonNumbersByValueButKeepsStringsLexical() {
        assertTrue(attributeValuesEquivalent(JsonPrimitive(BigDecimal("1.20")), JsonPrimitive(1.2)))
        assertFalse(
            attributeValuesEquivalent(JsonPrimitive(BigDecimal("1.20")), JsonPrimitive(1.3)),
        )
        assertFalse(attributeValuesEquivalent(JsonPrimitive("1.20"), JsonPrimitive("1.2")))
        assertFalse(attributeValuesEquivalent(JsonPrimitive("1.20"), JsonPrimitive(1.2)))
    }

    private fun definition(
        type: String,
        schema: kotlinx.serialization.json.JsonObject = buildJsonObject {},
    ) = AttributeDefinition(
        id = "definition-$type",
        stableKey = "property-$type",
        revision = 1,
        displayName = "Property $type",
        valueType = type,
        valueSchema = schema,
        facetable = false,
        searchable = true,
        displayPriority = 0,
        searchWeight = 1.0,
        applicableKindKeys = listOf("item"),
        isSystem = false,
        retiredAt = null,
        mutationPinSupported = true,
    )
}
