package io.github.lukaszliniewicz.pandary.sync

import io.github.lukaszliniewicz.pandary.printing.PrinterJson
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class CollectionContractTest {
    @Test
    fun replaceRequestKeepsIndependentMembershipVersionAndSet() {
        val encoded = PrinterJson.format.encodeToString(
            NodeCollectionsReplaceRequest(
                operationId = "0198ca25-1111-7000-8000-000000000010",
                expectedMembershipVersion = 4,
                collectionIds = listOf("0198ca25-1111-7000-8000-000000000020"),
            ),
        )
        val body = PrinterJson.format.decodeFromString<JsonObject>(encoded)
        assertEquals(4, body.getValue("expected_membership_version").jsonPrimitive.content.toInt())
        assertEquals(1, body.getValue("collection_ids").toString().count { it == '"' } / 2)
        assertTrue(body.containsKey("operation_id"))
    }

    @Test
    fun nodeDetailDefaultsCollectionsForOlderServerPayloads() {
        val detail = PrinterJson.format.decodeFromString<RemoteNodeDetail>(
            """
            {
              "id":"0198ca25-1111-7000-8000-000000000010",
              "parent_id":null,
              "kind":{"key":"item","display_name":"Item"},
              "provisional_name":"Wrench",
              "description":null,
              "record_state":"ready",
              "version":1,
              "properties":{},
              "created_at":"2026-08-21T00:00:00Z",
              "updated_at":"2026-08-21T00:00:00Z",
              "archived_at":null
            }
            """.trimIndent(),
        )
        assertEquals(0, detail.collectionMembershipVersion)
        assertTrue(detail.collections.isEmpty())
    }
}
