package io.github.lukaszliniewicz.pandary.sync

import io.github.lukaszliniewicz.pandary.data.hasAutomaticOriginalCover
import io.github.lukaszliniewicz.pandary.printing.PrinterJson
import java.math.BigDecimal
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class CatalogueSyncContractTest {
    @Test
    fun decodesTheFrozenOpaqueCursorContract() {
        val page = PrinterJson.format.decodeFromString<RemoteChangePage>(
            """
            {
              "contract_version":"pandary.sync.v1",
              "changes":[{
                "id":"0198ca25-1111-7000-8000-000000000001",
                "entity_type":"node",
                "entity_id":"0198ca25-1111-7000-8000-000000000002",
                "operation":"updated",
                "entity_version":4,
                "changed_fields":{"provisional_name":"Blue box"},
                "operation_id":"0198ca25-1111-7000-8000-000000000003",
                "created_at":"2026-08-04T10:00:00Z"
              }],
              "next_cursor":"0198ca25-1111-7000-8000-000000000001",
              "has_more":false
            }
            """.trimIndent(),
        ).requireSupportedContract()

        assertEquals("0198ca25-1111-7000-8000-000000000001", page.nextCursor)
        assertEquals(4, page.changes.single().entityVersion)
        assertTrue("sequence" !in PrinterJson.format.encodeToString(page))
    }

    @Test
    fun rejectsAnUnknownContractBeforeAdvancingTheCursor() {
        val page = RemoteChangePage("pandary.sync.v99", emptyList(), null, false)
        assertTrue(
            runCatching {
                page.requireSupportedContract()
            }.exceptionOrNull() is IllegalArgumentException,
        )
    }

    @Test
    fun strictlyDecodesAuthoritativeTombstoneReceiptsAndTreatsOnlyOmissionAsLegacy() {
        val active = deletionChange(
            tombstone = """
                {"tombstone_id":"0198ca25-1111-7000-8000-000000000010",
                 "node_id":"0198ca25-1111-7000-8000-000000000002","state":"active",
                 "deleted_at":"2026-08-13T10:00:00+00:00","deletion_version":2,
                 "purge_after":"2026-09-12T10:00:00Z","restored_at":null,
                 "restoration_version":null}
            """.trimIndent(),
        ).decodeAuthoritativeTombstone()
        requireNotNull(active)
        assertEquals(2, active.deletionVersion)
        assertEquals(null, active.restoredAt)

        val legacy = deletionChange(tombstone = null).decodeAuthoritativeTombstone()
        assertNull(legacy)

        listOf(
            // Present null is not an old server omitting the field.
            "null",
            // Uppercase UUID is valid UUID syntax but not canonical wire identity.
            """{"tombstone_id":"0198CA25-1111-7000-8000-000000000010",
                "node_id":"0198ca25-1111-7000-8000-000000000002","state":"active",
                "deleted_at":"2026-08-13T10:00:00Z","deletion_version":2,
                "purge_after":"2026-09-12T10:00:00Z","restored_at":null,"restoration_version":null}""",
            // Timestamp without a zone cannot be interpreted from a phone locale.
            """{"tombstone_id":"0198ca25-1111-7000-8000-000000000010",
                "node_id":"0198ca25-1111-7000-8000-000000000002","state":"active",
                "deleted_at":"2026-08-13T10:00:00","deletion_version":2,
                "purge_after":"2026-09-12T10:00:00Z","restored_at":null,"restoration_version":null}""",
            // A deletion receipt cannot claim a different entity version.
            """{"tombstone_id":"0198ca25-1111-7000-8000-000000000010",
                "node_id":"0198ca25-1111-7000-8000-000000000002","state":"active",
                "deleted_at":"2026-08-13T10:00:00Z","deletion_version":3,
                "purge_after":"2026-09-12T10:00:00Z","restored_at":null,"restoration_version":null}""",
        ).forEach { hostile ->
            assertTrue(
                deletionChange(hostile).let { change ->
                    runCatching(change::decodeAuthoritativeTombstone).isFailure
                },
            )
        }
    }

    @Test
    fun restoredTombstoneRequiresTheSamePositiveRestorationVersionAndCycleBounds() {
        val restored = deletionChange(
            operation = "restored",
            entityVersion = 3,
            tombstone = """
                {"tombstone_id":"0198ca25-1111-7000-8000-000000000010",
                 "node_id":"0198ca25-1111-7000-8000-000000000002","state":"restored",
                 "deleted_at":"2026-08-13T10:00:00Z","deletion_version":2,
                 "purge_after":"2026-09-12T10:00:00Z","restored_at":"2026-08-14T10:00:00Z",
                 "restoration_version":3}
            """.trimIndent(),
        ).decodeAuthoritativeTombstone()
        assertEquals(3, requireNotNull(restored).restorationVersion)

        val wrongCycle = deletionChange(
            operation = "restored",
            entityVersion = 3,
            tombstone = """
                {"tombstone_id":"0198ca25-1111-7000-8000-000000000010",
                 "node_id":"0198ca25-1111-7000-8000-000000000099","state":"restored",
                 "deleted_at":"2026-08-13T10:00:00Z","deletion_version":2,
                 "purge_after":"2026-09-12T10:00:00Z","restored_at":"2026-08-14T10:00:00Z",
                 "restoration_version":3}
            """.trimIndent(),
        )
        assertTrue(runCatching(wrongCycle::decodeAuthoritativeTombstone).isFailure)
    }

    private fun deletionChange(
        tombstone: String?,
        operation: String = "deleted",
        entityVersion: Int = 2,
    ): RemoteChange = RemoteChange(
        id = "0198ca25-1111-7000-8000-000000000001",
        entityType = "node",
        entityId = "0198ca25-1111-7000-8000-000000000002",
        operation = operation,
        entityVersion = entityVersion,
        changedFields = PrinterJson.format.parseToJsonElement("{}").jsonObject,
        operationId = "0198ca25-1111-7000-8000-000000000003",
        createdAt = "2026-08-13T10:00:00Z",
        tombstone = tombstone?.let(PrinterJson.format::parseToJsonElement),
    )

    @Test
    fun preservesLineageEventsInTheOfflineNodeSnapshot() {
        val node = PrinterJson.format.decodeFromString<RemoteNodeDetail>(
            """
            {
              "id":"0198ca25-1111-7000-8000-000000000010",
              "parent_id":null,
              "kind":{"key":"item","display_name":"Item"},
              "provisional_name":"Merged wrench",
              "description":null,
              "record_state":"ready",
              "version":3,
              "properties":{},
              "representative_media_id":null,
              "lineage_events":[{
                "id":"0198ca25-1111-7000-8000-000000000011",
                "event_type":"merge",
                "occurred_at":"2026-08-04T10:00:00Z",
                "detail":{"merged_quantity":4},
                "members":[{"node_id":"source","role":"source","position":0,"snapshot":{}}]
              }],
              "created_at":"2026-08-04T09:00:00Z",
              "updated_at":"2026-08-04T10:00:00Z",
              "archived_at":null
            }
            """.trimIndent(),
        )

        assertEquals("merge", node.lineageEvents.single()["event_type"]?.toString()?.trim('"'))
        assertTrue("lineage_events" in PrinterJson.format.encodeToString(node))
    }

    @Test
    fun parsesProcessingSummaryRequestedAtWithoutTreatingItAsCreationTime() {
        val node = PrinterJson.format.decodeFromString<RemoteNodeDetail>(
            """
            {
              "id":"0198ca25-1111-7000-8000-000000000010", "parent_id":null,
              "kind":{"key":"item","display_name":"Item"}, "provisional_name":null,
              "description":null, "record_state":"captured", "version":1, "properties":{},
              "processing_summary":{"has_unrepresented_active_run":true,
                "active_run":{"id":"0198ca25-1111-7000-8000-000000000011",
                "observation_id":null,"state":"running","source":"ingestion","origin":"automatic",
                "requested_at":"2026-08-21T10:00:00Z","started_at":null,"completed_at":null,
                "updated_at":"2026-08-21T10:01:00Z","retry_allowed":false}},
              "created_at":"2026-08-21T09:00:00Z", "updated_at":"2026-08-21T10:01:00Z", "archived_at":null
            }
            """.trimIndent(),
        )
        assertEquals("2026-08-21T10:00:00Z", node.processingSummary?.activeRun?.requestedAt)
        assertTrue(node.processingSummary?.hasUnrepresentedActiveRun == true)
    }

    @Test
    fun preservesOpaqueCropDerivativeStatusForStrictProjection() {
        val node = PrinterJson.format.decodeFromString<RemoteNodeDetail>(
            """
            {
              "id":"0198ca25-1111-7000-8000-000000000010",
              "parent_id":null,
              "kind":{"key":"item","display_name":"Item"},
              "provisional_name":"Split result",
              "description":null,
              "record_state":"ready",
              "version":1,
              "properties":{},
              "crop_derivative_status":{
                "state":"ready",
                "lineage_event_id":"0198ca25-1111-7000-8000-000000000011",
                "source_media_id":"0198ca25-1111-7000-8000-000000000012",
                "derivative_media_id":"0198ca25-1111-7000-8000-000000000013",
                "active_representative":true,
                "outbox_event_id":"0198ca25-1111-7000-8000-000000000014",
                "outbox_state":"completed",
                "attempts":1,
                "retry_generation":0,
                "next_attempt_at":null,
                "failure_code":null,
                "retryable":false
              },
              "created_at":"2026-08-14T10:00:00Z",
              "updated_at":"2026-08-14T10:01:00Z",
              "archived_at":null
            }
            """.trimIndent(),
        )

        assertEquals(
            "ready",
            requireNotNull(node.cropDerivativeStatus).jsonObject["state"]?.jsonPrimitive?.content,
        )
        assertTrue("crop_derivative_status" in PrinterJson.format.encodeToString(node))
    }

    @Test
    fun retryAfterIsANonNegotiableLowerBound() {
        val serverDelay = 123_000L
        assertTrue(retryDelayMillis(1, serverDelay, 7) >= serverDelay)
        assertTrue(retryDelayMillis(20, null, 7) <= 18 * 60_000L)
    }

    @Test
    fun serializesCaptureDefaultWithoutPinningARevisionOrChangingEntryMediaOrder() {
        val request = IngestionBatchRequest(
            id = "batch-id",
            clientOperationId = "operation-id",
            destinationNodeId = "destination-id",
            processingIntent = "default",
            mode = "single",
            title = "Workshop wrench",
            entries = listOf(
                IngestionEntryRequest(
                    id = "entry-id",
                    clientEntryId = "client-entry-id",
                    nodeId = "node-id",
                    observationId = "observation-id",
                    kind = "photo",
                    destinationNodeId = "destination-id",
                    provisionalName = "Workshop wrench",
                    note = "Needs classification",
                    capturedAt = "2026-08-12T12:00:00Z",
                    mediaAssetIds = listOf("media-first", "media-second"),
                    expectedUploadCount = 2,
                    quantity = 1,
                ),
            ),
        )

        val encoded = PrinterJson.format.parseToJsonElement(
            PrinterJson.format.encodeToString(request),
        ).jsonObject

        assertEquals("default", encoded["processing_intent"]?.jsonPrimitive?.content)
        assertTrue("processing_profile_revision_id" !in encoded)
        val entry = requireNotNull(encoded["entries"]?.jsonArray).single().jsonObject
        assertEquals("entry-id", entry["id"]?.jsonPrimitive?.content)
        assertEquals("node-id", entry["node_id"]?.jsonPrimitive?.content)
        assertEquals(
            listOf("media-first", "media-second"),
            requireNotNull(entry["media_asset_ids"]?.jsonArray).map { it.jsonPrimitive.content },
        )
    }

    @Test
    fun preservesLegacyCapturePayloadAndRequestWireShapeAcrossUpgrade() {
        val legacyPayload = PrinterJson.format.decodeFromString<CaptureOperationPayload>(
            """{"batch_id":"batch","entry_id":"entry","client_entry_id":"client","observation_id":"observation"}""",
        )
        assertEquals(null, legacyPayload.processingIntent)

        val legacyRequest = IngestionBatchRequest(
            id = "batch",
            clientOperationId = "operation",
            destinationNodeId = null,
            mode = "single",
            title = null,
            entries = emptyList(),
        )
        val encodedLegacyRequest = PrinterJson.format.parseToJsonElement(
            PrinterJson.format.encodeToString(legacyRequest),
        ).jsonObject
        assertTrue("processing_intent" !in encodedLegacyRequest)

        val encodedNewPayload = PrinterJson.format.parseToJsonElement(
            PrinterJson.format.encodeToString(legacyPayload.copy(processingIntent = "default")),
        ).jsonObject
        assertEquals("default", encodedNewPayload["processing_intent"]?.jsonPrimitive?.content)
    }

    @Test
    fun nodeUpdateKeepsDescriptionAbsentUnlessTheUserExplicitlyEditsIt() {
        val titleOnly = NodeUpdateRequest(
            operationId = "operation",
            expectedVersion = 4,
            provisionalName = "Corrected title",
        )
        val absent = PrinterJson.format.parseToJsonElement(
            PrinterJson.format.encodeToString(titleOnly),
        ).jsonObject
        assertTrue("description" !in absent)
        assertTrue("properties" !in absent)

        val clear = PrinterJson.format.parseToJsonElement(
            PrinterJson.format.encodeToString(titleOnly.copy(description = JsonNull)),
        ).jsonObject
        assertEquals(JsonNull, clear["description"])

        val replacement = PrinterJson.format.parseToJsonElement(
            PrinterJson.format.encodeToString(
                titleOnly.copy(description = JsonPrimitive("New note")),
            ),
        ).jsonObject
        assertEquals("New note", replacement["description"]?.jsonPrimitive?.content)
    }

    @Test
    fun representativeMediaRequestPinsVersionAndCanExplicitlyRestoreAutomaticSelection() {
        val operationId = "00000000-0000-0000-0000-000000000101"
        val automatic = PrinterJson.format.parseToJsonElement(
            PrinterJson.format.encodeToString(
                NodeRepresentativeMediaRequest(
                    operationId = operationId,
                    expectedVersion = 7,
                    mediaAssetId = null,
                ),
            ),
        ).jsonObject

        assertEquals(operationId, automatic["operation_id"]?.jsonPrimitive?.content)
        assertEquals(7, automatic["expected_version"]?.jsonPrimitive?.content?.toInt())
        assertEquals(JsonNull, automatic["media_asset_id"])
    }

    @Test
    fun automaticCoverRecognitionRejectsStoredPinsUnknownsAndWorkerCrops() {
        val originalId = "00000000-0000-0000-0000-000000000101"
        val workerCropId = "00000000-0000-0000-0000-000000000102"

        assertTrue(
            representativeDetail(
                representativeMediaId = null,
                representativeMediaSource = null,
                imageMediaIds = listOf(originalId),
            ).hasAutomaticOriginalCover(),
        )
        assertTrue(
            representativeDetail(
                representativeMediaId = null,
                representativeMediaSource = null,
            ).hasAutomaticOriginalCover(),
        )
        assertTrue(
            representativeDetail(
                representativeMediaId = originalId,
                representativeMediaSource = "automatic",
                imageMediaIds = listOf(originalId),
            ).hasAutomaticOriginalCover(),
        )
        assertFalse(
            representativeDetail(
                representativeMediaId = workerCropId,
                representativeMediaSource = "automatic",
                imageMediaIds = listOf(originalId),
            ).hasAutomaticOriginalCover(),
        )
        assertFalse(
            representativeDetail(
                representativeMediaId = originalId,
                representativeMediaSource = "manual",
                imageMediaIds = listOf(originalId),
            ).hasAutomaticOriginalCover(),
        )
        assertFalse(
            representativeDetail(
                representativeMediaId = originalId,
                representativeMediaSource = "unknown",
                imageMediaIds = listOf(originalId),
            ).hasAutomaticOriginalCover(),
        )
    }

    @Test
    fun legacyTitleOnlyPayloadDecodesAsUntouchedAndUsesServerDigestCompatibleSparseWire() {
        val legacyPayload = PrinterJson.format.decodeFromString<NodeEditOperationPayload>(
            """{"expected_version":4,"provisional_name":"Corrected title","description":null,"properties":null}""",
        )
        assertFalse(legacyPayload.descriptionEdited)

        val upgraded = PrinterJson.format.parseToJsonElement(
            PrinterJson.format.encodeToString(
                legacyPayload.toNodeUpdateRequest(
                    operationId = "operation",
                ),
            ),
        ).jsonObject
        assertTrue("description" !in upgraded)
        assertTrue("properties" !in upgraded)

        // update_node hashes a Pydantic model with absent and null fields normalized,
        // so this sparse retry retains the operation's idempotency identity.
    }

    @Test
    fun quantitySplitWirePinsOperationVersionResultIdsAndConservedParts() {
        val request = NodeSplitRequest(
            operationId = "0198ca25-1111-7000-8000-000000000001",
            expectedVersion = 7,
            parts = listOf(
                NodeSplitPartRequest(
                    id = "0198ca25-1111-7000-8000-000000000002",
                    provisionalName = "Cable ties · drawer",
                    quantity = 2,
                ),
                NodeSplitPartRequest(
                    id = "0198ca25-1111-7000-8000-000000000003",
                    provisionalName = "Cable ties · bench",
                    quantity = 3,
                ),
            ),
            note = "Quantity split from Android",
        )

        val encoded = PrinterJson.format.parseToJsonElement(
            PrinterJson.format.encodeToString(request),
        ).jsonObject
        assertEquals(7, encoded["expected_version"]?.jsonPrimitive?.content?.toInt())
        assertEquals(true, encoded["inherit_source_facts"]?.jsonPrimitive?.content?.toBoolean())
        assertEquals(
            listOf(2, 3),
            requireNotNull(encoded["parts"]?.jsonArray).map { part ->
                part.jsonObject["quantity"]?.jsonPrimitive?.content?.toInt()
            },
        )
        assertEquals(
            "0198ca25-1111-7000-8000-000000000002",
            requireNotNull(encoded["parts"]?.jsonArray).first().jsonObject["id"]
                ?.jsonPrimitive?.content,
        )
    }

    @Test
    fun legacyQuantitySplitPayloadDecodesAndKeepsItsExactSparseRequestBody() {
        val operationId = "0198ca25-1111-7000-8000-000000000001"
        val legacyPayloadJson = """{"expected_version":7,"source_quantity":5,"parts":[{"i""" +
            """d":"0198ca25-1111-7000-8000-000000000002","name":"Cable """ +
            """ties · drawer","quantity":2},{"id":"0198ca25-1111-7000-8""" +
            """000-000000000003","name":"Cable ties · bench","quantit""" +
            """y":3}],"note":"Quantity split from Android"}"""
        val payload = PrinterJson.format.decodeFromString<NodeSplitOperationPayload>(
            legacyPayloadJson,
        )

        assertEquals(5, payload.sourceQuantity)
        assertEquals(
            listOf("Cable ties · drawer", "Cable ties · bench"),
            payload.parts.map {
                it.name
            },
        )
        assertEquals(legacyPayloadJson, PrinterJson.format.encodeToString(payload))
        assertNull(payload.inheritSourceFacts)
        assertEquals(
            """{"operation_id":"$operationId","expected_version":7,"inherit_source_facts":true,"parts":[{"id":"0198ca25-1111-7000-8000-000000000002","provisional_name":"Cable ties · drawer","quantity":2},{"id":"0198ca25-1111-7000-8000-000000000003","provisional_name":"Cable ties · bench","quantity":3}],"note":"Quantity split from Android"}""",
            PrinterJson.format.encodeToString(payload.toNodeSplitRequest(operationId)),
        )
    }

    @Test
    fun legacyQuantitySplitWithNullNoteKeepsTheExactNullPayloadAndRequestShape() {
        val operationId = "0198ca25-1111-7000-8000-000000000001"
        val legacyPayloadJson = """{"expected_version":7,"source_quantity":5,"parts":[{"i""" +
            """d":"0198ca25-1111-7000-8000-000000000002","name":"Cable """ +
            """ties · drawer","quantity":2},{"id":"0198ca25-1111-7000-8""" +
            """000-000000000003","name":"Cable ties · bench","quantit""" +
            """y":3}],"note":null}"""
        val payload = PrinterJson.format.decodeFromString<NodeSplitOperationPayload>(
            legacyPayloadJson,
        )

        assertEquals(legacyPayloadJson, PrinterJson.format.encodeToString(payload))
        assertEquals(
            """{"operation_id":"$operationId","expected_version":7,"inherit_source_facts":true,"parts":[{"id":"0198ca25-1111-7000-8000-000000000002","provisional_name":"Cable ties · drawer","quantity":2},{"id":"0198ca25-1111-7000-8000-000000000003","provisional_name":"Cable ties · bench","quantity":3}],"note":null}""",
            PrinterJson.format.encodeToString(payload.toNodeSplitRequest(operationId)),
        )
    }

    @Test
    fun completeSplitRequestSerializesProposalCropAndNoNewNullKeys() {
        val request = NodeSplitOperationPayload(
            expectedVersion = 7,
            proposalId = "0198ca25-1111-7000-8000-000000000010",
            inheritSourceFacts = false,
            parts = listOf(
                NodeSplitOperationPart(
                    id = "0198ca25-1111-7000-8000-000000000002",
                    proposalPosition = 0,
                    kindKey = "item",
                    provisionalName = "Cable ties · drawer",
                    description = "Drawer allocation",
                    quantity = 2,
                    crop = NodeSplitCrop(
                        sourceMediaId = "0198ca25-1111-7000-8000-000000000020",
                        rect = NodeSplitCropRect(
                            x = BigDecimal("0.125"),
                            y = BigDecimal("0"),
                            width = BigDecimal("0.5"),
                            height = BigDecimal("1"),
                        ),
                    ),
                ),
                NodeSplitOperationPart(
                    id = "0198ca25-1111-7000-8000-000000000003",
                    proposalPosition = 1,
                    kindKey = "item",
                    provisionalName = "Cable ties · bench",
                    description = "Bench allocation",
                    quantity = 3,
                    representativeMediaId = "0198ca25-1111-7000-8000-000000000021",
                ),
            ),
            note = "Reviewed on Android",
        ).toNodeSplitRequest("0198ca25-1111-7000-8000-000000000001")

        val encoded = PrinterJson.format.parseToJsonElement(
            PrinterJson.format.encodeToString(request),
        ).jsonObject
        assertEquals(
            "0198ca25-1111-7000-8000-000000000010",
            encoded["proposal_id"]?.jsonPrimitive?.content,
        )
        assertEquals(false, encoded["inherit_source_facts"]?.jsonPrimitive?.content?.toBoolean())
        val first = requireNotNull(encoded["parts"]?.jsonArray).first().jsonObject
        assertEquals(0, first["proposal_position"]?.jsonPrimitive?.content?.toInt())
        assertEquals("item", first["kind_key"]?.jsonPrimitive?.content)
        val crop = requireNotNull(first["crop"]?.jsonObject)
        assertEquals(
            "0198ca25-1111-7000-8000-000000000020",
            crop["source_media_id"]?.jsonPrimitive?.content,
        )
        assertEquals(NORMALIZED_ORIENTATION_V1, crop["coordinate_space"]?.jsonPrimitive?.content)
        val rect = requireNotNull(crop["rect"]?.jsonObject)
        assertFalse(requireNotNull(rect["x"]?.jsonPrimitive).isString)
        assertEquals("0.125", rect["x"]?.jsonPrimitive?.content)

        val richWithoutInheritance = NodeSplitOperationPayload(
            expectedVersion = 7,
            parts = listOf(
                NodeSplitOperationPart(
                    id = "0198ca25-1111-7000-8000-000000000031",
                    provisionalName = "First general result",
                ),
                NodeSplitOperationPart(
                    id = "0198ca25-1111-7000-8000-000000000032",
                    provisionalName = "Second general result",
                ),
            ),
        ).toNodeSplitRequest("0198ca25-1111-7000-8000-000000000001")
        assertFalse(richWithoutInheritance.inheritSourceFacts)
        assertTrue(
            NodeSplitOperationPayload(
                expectedVersion = 7,
                inheritSourceFacts = true,
                parts = listOf(
                    NodeSplitOperationPart(
                        id = "0198ca25-1111-7000-8000-000000000033",
                        provisionalName = "Explicit inherited result",
                    ),
                    NodeSplitOperationPart(
                        id = "0198ca25-1111-7000-8000-000000000034",
                        provisionalName = "Other explicit inherited result",
                    ),
                ),
            ).toNodeSplitRequest("0198ca25-1111-7000-8000-000000000001").inheritSourceFacts,
        )

        val sparse = PrinterJson.format.parseToJsonElement(
            PrinterJson.format.encodeToString(
                NodeSplitRequest(
                    operationId = request.operationId,
                    expectedVersion = request.expectedVersion,
                    parts = listOf(NodeSplitPartRequest(id = request.parts.first().id)),
                ),
            ),
        ).jsonObject
        assertFalse("proposal_id" in sparse)
        assertTrue(sparse["note"] is JsonNull)
        val sparsePart = requireNotNull(sparse["parts"]?.jsonArray).single().jsonObject
        assertFalse("proposal_position" in sparsePart)
        assertFalse("kind_key" in sparsePart)
        assertFalse("provisional_name" in sparsePart)
        assertFalse("description" in sparsePart)
        assertFalse("quantity" in sparsePart)
        assertFalse("representative_media_id" in sparsePart)
        assertFalse("crop" in sparsePart)
    }

    @Test
    fun proposalSplitRequiresEveryExactResultPosition() {
        fun payload(
            positions: List<Int?>,
            proposalId: String? = "0198ca25-1111-7000-8000-000000000010",
        ) = NodeSplitOperationPayload(
            expectedVersion = 7,
            proposalId = proposalId,
            parts = positions.mapIndexed { index, position ->
                NodeSplitOperationPart(
                    id = "0198ca25-1111-7000-8000-0000000000${index + 20}",
                    proposalPosition = position,
                    provisionalName = "Result $index",
                )
            },
        )

        assertTrue(
            runCatching {
                payload(listOf(0, null)).toNodeSplitRequest("0198ca25-1111-7000-8000-000000000001")
            }.isFailure,
        )
        assertTrue(
            runCatching {
                payload(listOf(0, 2)).toNodeSplitRequest("0198ca25-1111-7000-8000-000000000001")
            }.isFailure,
        )
        assertTrue(
            runCatching {
                payload(listOf(0, 1), proposalId = null)
                    .toNodeSplitRequest("0198ca25-1111-7000-8000-000000000001")
            }.isFailure,
        )
        assertEquals(
            listOf(0, 1),
            payload(listOf(0, 1)).toNodeSplitRequest("0198ca25-1111-7000-8000-000000000001")
                .parts.map(NodeSplitPartRequest::proposalPosition),
        )
    }

    private fun representativeDetail(
        representativeMediaId: String?,
        representativeMediaSource: String?,
        imageMediaIds: List<String> = emptyList(),
    ) = RemoteNodeDetail(
        id = "node-cover-provenance",
        parentId = null,
        kind = RemoteNodeKind("item", "Item"),
        provisionalName = "Cover provenance",
        description = null,
        recordState = "ready",
        version = 1,
        properties = buildJsonObject {},
        observations = if (imageMediaIds.isEmpty()) {
            emptyList()
        } else {
            listOf(
                buildJsonObject {
                    putJsonArray("media") {
                        imageMediaIds.forEach { mediaId ->
                            add(
                                buildJsonObject {
                                    put("id", mediaId)
                                    put("mime_type", "image/jpeg")
                                },
                            )
                        }
                    }
                },
            )
        },
        representativeMediaId = representativeMediaId,
        representativeMediaSource = representativeMediaSource,
        createdAt = "2026-08-13T10:00:00Z",
        updatedAt = "2026-08-13T10:01:00Z",
        archivedAt = null,
    )
}
