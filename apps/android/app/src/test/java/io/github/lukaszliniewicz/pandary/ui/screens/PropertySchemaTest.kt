package io.github.lukaszliniewicz.pandary.ui.screens

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test

class PropertySchemaTest {
    @Test
    fun aChoiceKeepsItsComma() {
        assertEquals(
            json("""{"enum":["Red, dark","Blue"]}"""),
            schema(valueType = "enum", enumChoices = "Red, dark\n  Blue \n\n"),
        )
    }

    @Test
    fun repeatedChoicesAreRefused() {
        assertThrows(IllegalArgumentException::class.java) {
            schema(valueType = "enum", enumChoices = "Red\nRed")
        }
    }

    @Test
    fun changingABoundKeepsTheUnits() {
        val existing = json("""{"minimum":0,"units":["GB","TB"],"default_unit":"GB"}""")

        assertEquals(
            json("""{"minimum":0.0,"maximum":100.0,"units":["GB","TB"],"default_unit":"GB"}"""),
            schema(existing = existing, minimum = "0", maximum = "100"),
        )
    }

    @Test
    fun anUntouchedNumberSchemaIsNotRewritten() {
        val existing = json("""{"minimum":0,"units":["V"],"default_unit":"V"}""")

        // The same value back means the revision leaves the schema out altogether.
        assertEquals(existing, schema(existing = existing, minimum = "0"))
    }

    private fun schema(
        existing: JsonObject? = null,
        valueType: String = "number",
        enumChoices: String = "",
        minimum: String = "",
        maximum: String = "",
    ): JsonObject = propertySchema(
        existing = existing,
        valueType = valueType,
        enumChoices = enumChoices,
        minimum = minimum,
        maximum = maximum,
        integerOnly = false,
    )

    private fun json(text: String): JsonObject = Json.parseToJsonElement(text).jsonObject
}
