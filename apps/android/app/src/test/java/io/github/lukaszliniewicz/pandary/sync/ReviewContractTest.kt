package io.github.lukaszliniewicz.pandary.sync

import java.math.BigDecimal
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ReviewContractTest {
    @Test
    fun projectsOnlyBoundedCurrentDecompositionAndRetainsWebOnlyCropSignal() {
        val result = decodeReviewInbox(
            body = inbox(
                value = """[{"title":"Desk lamp","description":"Warm white","attrib""" +
                    """utes":[{"key":"quantity","value":2}],"kind_key":"ite""" +
                    """m","media_asset_ids":["${id(30)}"],"crop":{"nonsense":tr""" +
                    """ue}},{"title":{"value":"USB cable"},"quantity":1,"media_""" +
                    """asset_ids":[]}]""",
            ),
            limit = 100,
        )

        assertEquals(1, result.size)
        val proposal = result.single()
        assertEquals(2, proposal.items.size)
        assertEquals(2, proposal.items.first().quantity)
        assertEquals("item", proposal.items.first().kindKey)
        assertEquals(listOf(id(30)), proposal.items.first().mediaAssetIds)
        assertTrue(proposal.items.first().containsCrop)
        assertFalse(proposal.items.last().containsCrop)
    }

    @Test
    fun acceptsCurrentServerUnitMetadataAlongsideSplitSuggestions() {
        val body = Json.parseToJsonElement(
            inbox(value = """[{"title":"Lamp"},{"title":"Cable"}]"""),
        ).jsonObject
        val proposals = body.getValue("proposals").jsonArray
        val attribute = JsonObject(
            proposals.last().jsonObject + mapOf(
                "subject_type" to JsonPrimitive("attribute"),
                "field_key" to JsonPrimitive("length"),
                "value" to JsonPrimitive(12),
                "unit" to JsonPrimitive("mm"),
                "value_type" to JsonPrimitive("number"),
            ),
        )
        val response = JsonObject(
            body + ("proposals" to JsonArray(listOf(attribute, proposals.first()))),
        )

        val result = decodeReviewInbox(response.toString(), 100)

        assertEquals(1, result.size)
        assertEquals(listOf("Lamp", "Cable"), result.single().items.map { it.name })
    }

    @Test
    fun acceptsReviewResponseWithoutUnitForOlderServers() {
        val body = inbox(value = """[{"title":"Lamp"},{"title":"Cable"}]""")
            .replace("\"unit\":null,", "")

        assertEquals(1, decodeReviewInbox(body, 100).size)
    }

    @Test
    fun skipsMalformedDecompositionValueButToleratesUnknownContractFields() {
        val valid = Json.parseToJsonElement(
            inbox(value = """[{"title":"Lamp"},{"title":"Cable"}]"""),
        ).jsonObject
        val malformed = decodeReviewInbox(inbox(value = """[{"title":"Only one"}]"""), 100)
        assertTrue(malformed.isEmpty())

        // A newer server may add fields to the envelope...
        val unknownEnvelope = valid.toString().dropLast(1) + ",\"unexpected\":true}"
        assertEquals(1, decodeReviewInbox(unknownEnvelope, 100).size)

        // ...or to an individual proposal. Both must still decode.
        val proposal = valid.getValue("proposals").jsonArray.first().jsonObject
        val proposalWithUnknownField = JsonObject(
            valid + (
                "proposals" to JsonArray(
                    listOf(JsonObject(proposal + ("future_proposal_field" to JsonPrimitive("x")))),
                )
                ),
        )
        assertEquals(1, decodeReviewInbox(proposalWithUnknownField.toString(), 100).size)

        // Required fields stay required, so a genuinely unusable payload still fails.
        val missingRequired = JsonObject(
            valid + (
                "proposals" to JsonArray(listOf(JsonObject(proposal - "node_id")))
                ),
        )
        assertTrue(runCatching { decodeReviewInbox(missingRequired.toString(), 100) }.isFailure)
    }

    @Test
    fun skipsProposalWithInvalidAssignedMediaOrKind() {
        val invalidMedia = decodeReviewInbox(
            inbox(value = """[{"title":"One","media_asset_ids":["not-a-uuid"]},{"title":"Two"}]"""),
            100,
        )
        val invalidKind = decodeReviewInbox(
            inbox(value = """[{"title":"One","kind_key":"bad key"},{"title":"Two"}]"""),
            100,
        )
        assertTrue(invalidMedia.isEmpty())
        assertTrue(invalidKind.isEmpty())
    }

    @Test
    fun acceptsFullNormalizedItemSurfaceAndServerKindGrammar() {
        val body = inbox(
            value = """[{"title":"One","search_description":"find me","transcri""" +
                """ption":{"value":"spoken","confidence":0.8},"ocr_text":"l""" +
                """abel","attributes":[{"key":"quantity","value":2}],"taxon""" +
                """omy_paths":[{"path":["Things"],"confidence":0.7}],"tag""" +
                """s":["tag"],"kind_key":"3d-print","media_indices":[1],"me""" +
                """dia_asset_ids":["${id(30)}"]},{"title":"Two","kind_ke""" +
                """y":"3d-print"}]""",
        ).replace("\"node_kind\":\"item\"", "\"node_kind\":\"3d-print\"")

        val proposal = decodeReviewInbox(body, 100).single()

        assertEquals("3d-print", proposal.nodeKindKey)
        assertEquals("3d-print", proposal.items.first().kindKey)
        assertEquals(2, proposal.items.first().quantity)
        assertEquals(listOf(id(30)), proposal.items.first().mediaAssetIds)
    }

    @Test
    fun ignoresAdvisoryNonNumericQuantityButKeepsNumericQuantityAndRejectsMalformedAttributes() {
        val advisory = decodeReviewInbox(
            inbox(
                value = """[{"title":"Counted later","attributes":[{"key":"quantit""" +
                    """y","value":{"unit":"count","confidence":1.0}}]},{"titl""" +
                    """e":"Numeric","attributes":[{"key":"quantity","value":4}]""" +
                    """}]""",
            ),
            100,
        ).single()

        assertEquals(null, advisory.items.first().quantity)
        assertEquals(4, advisory.items.last().quantity)

        val malformed = decodeReviewInbox(
            inbox(
                value = """[{"title":"Bad attribute","attributes":[{"key":"quantit""" +
                    """y","value":{"unit":"count","confidence":"certain"}}]},""" +
                    """{"title":"Other"}]""",
            ),
            100,
        )
        assertTrue(malformed.isEmpty())
    }

    @Test
    fun projectsNestedQuantityEnvelopeAndRejectsMalformedNestedQuantities() {
        val nested = decodeReviewInbox(
            inbox(
                value = """[{"title":"Screw group","attributes":[{"key":"quantit""" +
                    """y","value":{"unit":"group","quantity":1}}]},{"title":"Wa""" +
                    """sher group","attributes":[{"key":"quantity","value":{"un""" +
                    """it":"group","quantity":2,"confidence":0.9}}]}]""",
            ),
            100,
        ).single()

        assertEquals(1, nested.items.first().quantity)
        assertEquals(2, nested.items.last().quantity)

        val malformedValues = listOf(
            """{"quantity":0}""",
            """{"quantity":-1}""",
            """{"quantity":1.5}""",
            """{"quantity":1e999}""",
            """{"quantity":"1"}""",
            """{"quantity":1,"unexpected":true}""",
            """{"quantity":1,"confidence":2.0}""",
            """{"quantity":1,"confidence":1e999}""",
            """{"quantity":1,"unit":"${"u".repeat(41)}"}""",
        )
        malformedValues.forEach { value ->
            val malformed = decodeReviewInbox(
                inbox(
                    value = """[{"title":"Bad quantity","attributes":[{"key":"quantit""" +
                        """y","value":$value}]},{"title":"Other"}]""",
                ),
                100,
            )
            assertTrue("Malformed nested quantity should fail closed: $value", malformed.isEmpty())
        }
    }

    @Test
    fun retainsOnlyExactAssignedCanonicalModelCropAsAdvisory() {
        val valid = decodeReviewInbox(
            inbox(
                value = """[{"title":"One","media_asset_ids":["${id(30)}"],"crop":""" +
                    """{"source_media_id":"${id(30)}","coordinate_space":"norma""" +
                    """lized_orientation_v1","rect":{"x":"0.1","y":0,"width":0.""" +
                    """5,"height":1}}},{"title":"Two"}]""",
            ),
            100,
        ).single().items.first()
        assertFalse(valid.containsCrop)
        assertEquals(id(30), valid.suggestedCrop?.sourceMediaId)
        assertEquals(BigDecimal("0.1"), valid.suggestedCrop?.rect?.x)

        val malformedButUsable = decodeReviewInbox(
            inbox(
                value = """[{"title":"One","media_asset_ids":["${id(30)}"],"crop":""" +
                    """{"source_media_id":"${id(31)}","coordinate_space":"norma""" +
                    """lized_orientation_v1","rect":{"x":0,"y":0,"width":1,"hei""" +
                    """ght":1}}},{"title":"Two"}]""",
            ),
            100,
        ).single().items.first()
        assertTrue(malformedButUsable.containsCrop)
        assertEquals(null, malformedButUsable.suggestedCrop)
    }

    @Test
    fun keepsAProposalForACaptureWithMoreThanTwentyPhotos() {
        val ids = (100 until 132).map(::id)
        val indices = (1..32).joinToString(",")
        val body = Json.parseToJsonElement(
            inbox(
                value = """[{"title":"Lamp","media_indices":[$indices],"media_asset_ids":[""" +
                    ids.joinToString(",") { "\"$it\"" } + """]},{"title":"Cable"}]""",
            ),
        ).jsonObject
        val evidence = JsonArray(
            ids.map { mediaId ->
                JsonObject(
                    mapOf(
                        "id" to JsonPrimitive(mediaId),
                        "mime_type" to JsonPrimitive("image/jpeg"),
                    ),
                )
            },
        )
        val proposal = JsonObject(
            body.getValue(
                "proposals",
            ).jsonArray.first().jsonObject + ("evidence_media" to evidence),
        )
        val response = JsonObject(body + ("proposals" to JsonArray(listOf(proposal))))

        val result = decodeReviewInbox(response.toString(), 100)

        assertEquals(ids, result.single().items.first().mediaAssetIds)
    }

    private fun inbox(value: String): String = """
        {"proposals":[
          {"id":"${id(
        1,
    )}","node_id":"${id(
        2,
    )}","node_title":"Desk capture","node_kind":"item","representative_media_id":null,"subject_type":"decomposition","field_key":"record_split","value":$value,"unit":null,"value_type":"item_list","value_schema":{},"previous_value":null,"source_kind":"model","confidence":0.85,"evidence_note":"split these","evidence_media":[{"id":"${id(
        3,
    )}","mime_type":"image/jpeg"}],"created_at":"2026-08-14T10:00:00Z"},
          {"id":"${id(
        4,
    )}","node_id":"${id(
        2,
    )}","node_title":"Desk capture","node_kind":"item","representative_media_id":null,"subject_type":"field","field_key":"title","value":"ignore","unit":null,"value_type":"text","value_schema":{},"previous_value":null,"source_kind":"model","confidence":0.85,"evidence_note":null,"evidence_media":[],"created_at":"2026-08-14T10:00:00Z"}
        ],"affected_record_count":1}
    """.trimIndent()

    private fun id(value: Int): String =
        "00000000-0000-0000-0000-${value.toString().padStart(12, '0')}"
}
