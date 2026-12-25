package io.github.lukaszliniewicz.pandary.sync

import io.github.lukaszliniewicz.pandary.printing.PrinterJson
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class AttributeDefinitionLiveSchemaTest {
    @Test
    fun liveServerDefinitionShapesDecodeAndValidateWithoutLoss() {
        val definitions = listOf(
            M_AH to liveDefinition("battery_capacity", "number", M_AH),
            QUANTITY to liveDefinition("quantity", "number", QUANTITY),
            "{}" to liveDefinition("condition", "enum", "{}"),
            JSON_SCHEMA to liveDefinition("purchase_price", "json", JSON_SCHEMA),
            """{"units":["mm"],"default_unit":"mm"}""" to
                liveDefinition(
                    "dimensions",
                    "measurement",
                    """{"units":["mm"],"default_unit":"mm"}""",
                ),
            """{"minimum":-5000,"maximum":2100}""" to
                liveDefinition("estimated_era", "interval", """{"minimum":-5000,"maximum":2100}"""),
            "{}" to liveDefinition("serial", "identifier", "{}"),
            "{}" to liveDefinition("acquired_on", "date", "{}"),
        )

        definitions.forEach { (expectedSchema, definition) ->
            validateDefinition(definition, NODE_KINDS)
            assertEquals(
                "value_schema changed while decoding ${definition.key}",
                PrinterJson.format.parseToJsonElement(expectedSchema),
                definition.valueSchema,
            )
        }
    }

    @Test
    fun phoneOffersSchemaEditingOnlyWhenEveryMemberIsModelled() {
        assertFalse(liveDefinition("battery_capacity", "number", M_AH).supportsPhoneSchemaEditing())
        assertFalse(liveDefinition("quantity", "number", QUANTITY).supportsPhoneSchemaEditing())
        assertTrue(liveDefinition("condition", "enum", "{}").supportsPhoneSchemaEditing())
        assertFalse(
            liveDefinition("purchase_price", "json", JSON_SCHEMA).supportsPhoneSchemaEditing(),
        )
        assertFalse(liveDefinition("dimensions", "measurement", "{}").supportsPhoneSchemaEditing())
        assertFalse(liveDefinition("estimated_era", "interval", "{}").supportsPhoneSchemaEditing())
        assertTrue(liveDefinition("serial", "identifier", "{}").supportsPhoneSchemaEditing())
        assertTrue(liveDefinition("acquired_on", "date", "{}").supportsPhoneSchemaEditing())
        assertTrue(
            liveDefinition("plain_number", "number", """{"minimum":0,"maximum":9,"integer":true}""")
                .supportsPhoneSchemaEditing(),
        )
    }

    @Test
    fun schemaEditThatWouldDropServerKeysIsRefused() {
        val withUnits = liveDefinition("battery_capacity", "number", M_AH)
        val json = liveDefinition("purchase_price", "json", JSON_SCHEMA)

        assertRefused(
            withUnits,
            AttributeDefinitionRevisionRequest(
                expectedRevision = 1,
                valueSchema = PrinterJson.format.parseToJsonElement(
                    """{"minimum":1}""",
                ).jsonObject,
            ),
        )
        assertRefused(
            json,
            AttributeDefinitionRevisionRequest(
                expectedRevision = 1,
                valueSchema = JsonObject(emptyMap()),
            ),
        )
    }

    @Test
    fun schemaEditForFullyModelledDefinitionIsAccepted() {
        val plain = liveDefinition("plain_number", "number", """{"minimum":0}""")

        validateRevisionRequest(
            AttributeDefinitionRevisionRequest(
                expectedRevision = 1,
                valueSchema = PrinterJson.format.parseToJsonElement(
                    """{"minimum":1,"maximum":10,"integer":true}""",
                ).jsonObject,
            ),
            plain,
            NODE_KINDS,
        )

        assertTrue(plain.supportsPhoneSchemaEditing())
    }

    private fun assertRefused(
        definition: RemoteAttributeDefinition,
        request: AttributeDefinitionRevisionRequest,
    ) {
        val failure = runCatching {
            validateRevisionRequest(request, definition, NODE_KINDS)
        }.exceptionOrNull()

        assertTrue(failure is IllegalArgumentException)
        assertTrue(failure?.message.orEmpty().contains("web app"))
    }

    private fun liveDefinition(
        key: String,
        valueType: String,
        valueSchema: String,
    ): RemoteAttributeDefinition {
        val json = """
            {
              "id": "${idFor(key)}",
              "key": "$key",
              "revision": 3,
              "display_name": "$key",
              "value_type": "$valueType",
              "value_schema": $valueSchema,
              "facetable": false,
              "searchable": true,
              "display_priority": 0,
              "search_weight": 1.0,
              "applicable_kind_keys": ["item"],
              "is_system": false,
              "retired_at": null,
              "mutation_pin_supported": true
            }
        """.trimIndent()
        return PrinterJson.format.decodeFromString(json)
    }

    private fun idFor(key: String): String {
        val suffix = (key.hashCode().toLong() and 0xFFFFFFF).toString(16).padStart(12, '0')
        return "019ff900-0000-7000-8000-$suffix"
    }

    private companion object {
        const val M_AH = """{"units":["mAh"],"minimum":0,"default_unit":"mAh"}"""
        const val QUANTITY =
            """{"integer":true,"maximum":1000000,"minimum":1,"pandary_default":"quantity_v1"}"""
        const val JSON_SCHEMA =
            """{"type":"object","properties":{"amount":{"type":"number"}}}"""

        val NODE_KINDS = listOf(
            RemoteManagedNodeKind(
                id = "019ff900-0000-7000-8000-000000000002",
                key = "item",
                displayName = "Item",
                version = 1,
            ),
        )
    }
}
