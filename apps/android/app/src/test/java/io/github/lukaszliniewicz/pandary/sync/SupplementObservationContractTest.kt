package io.github.lukaszliniewicz.pandary.sync

import io.github.lukaszliniewicz.pandary.printing.PrinterJson
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class SupplementObservationContractTest {
    @Test
    fun appendEvidenceValidatesTextOnlyAndMixedSourcesWithoutTrimming() {
        request().requireValidAppendEvidence()
        request().copy(
            rawUserText = null,
            mediaAssetIds = listOf(MEDIA_ID),
        ).requireValidAppendEvidence()
        assertThrows(IllegalArgumentException::class.java) {
            request().copy(rawUserText = null).requireValidAppendEvidence()
        }
        assertThrows(IllegalArgumentException::class.java) {
            request().copy(mediaAssetIds = listOf(MEDIA_ID, MEDIA_ID)).requireValidAppendEvidence()
        }
        assertThrows(IllegalArgumentException::class.java) {
            request().copy(rawUserText = "x".repeat(100_001)).requireValidAppendEvidence()
        }
        assertThrows(java.time.format.DateTimeParseException::class.java) {
            request().copy(capturedAt = "2026-10-12T10:00:00").requireValidAppendEvidence()
        }
    }

    @Test
    fun acknowledgementRequiresExactTargetObservationRawTextAndOrderedMedia() {
        val request = request().copy(mediaAssetIds = listOf(MEDIA_ID))
        detail(request).requireAppendAcknowledgement(NODE_ID, request)
        assertThrows(IllegalArgumentException::class.java) {
            detail(request).copy(id = MEDIA_ID).requireAppendAcknowledgement(NODE_ID, request)
        }
        assertThrows(IllegalArgumentException::class.java) {
            detail(
                request.copy(rawUserText = "trimmed"),
            ).requireAppendAcknowledgement(NODE_ID, request)
        }
        assertThrows(IllegalArgumentException::class.java) {
            detail(
                request.copy(mediaAssetIds = emptyList()),
            ).requireAppendAcknowledgement(NODE_ID, request)
        }
        assertThrows(IllegalArgumentException::class.java) {
            detail(
                request,
            ).copy(observations = emptyList()).requireAppendAcknowledgement(NODE_ID, request)
        }
    }

    @Test
    fun supplementalUploadOmitsIngestionEntryWhileNormalUploadRetainsIt() {
        val upload = UploadSessionRequest(
            clientUploadId = MEDIA_ID,
            expectedSha256 = "a".repeat(64),
            expectedSize = 7L,
            mimeType = "image/jpeg",
        )
        assertFalse(PrinterJson.format.encodeToString(upload).contains("ingestion_entry_id"))
        assertTrue(
            PrinterJson.format.encodeToString(upload.copy(ingestionEntryId = NODE_ID))
                .contains("ingestion_entry_id"),
        )
    }

    private fun request() = NodeObservationAppendRequest(
        observationId = OBSERVATION_ID,
        clientOperationId = OPERATION_ID,
        rawUserText = "  exact raw text  ",
        capturedAt = "2026-10-12T10:00:00Z",
    )

    private fun detail(request: NodeObservationAppendRequest) = RemoteNodeDetail(
        id = NODE_ID, parentId = null, kind = RemoteNodeKind("item", "Item"),
        provisionalName = "Glasses", description = null, recordState = "ready", version = 5,
        properties = buildJsonObject {},
        observations = listOf(
            buildJsonObject {
                put("id", request.observationId)
                put("raw_user_text", request.rawUserText?.let(::JsonPrimitive) ?: JsonNull)
                put("captured_at", request.capturedAt?.let(::JsonPrimitive) ?: JsonNull)
                putJsonArray("media") {
                    request.mediaAssetIds.forEachIndexed { index, id ->
                        add(
                            buildJsonObject {
                                put("id", id)
                                put("position", index)
                            },
                        )
                    }
                }
            },
        ),
        createdAt = "2026-10-12T10:00:00Z", updatedAt = "2026-10-12T10:00:00Z", archivedAt = null,
    )

    private companion object {
        const val NODE_ID = "0198ca25-1111-7000-8000-000000000004"
        const val OBSERVATION_ID = "0198ca25-1111-7000-8000-000000000005"
        const val OPERATION_ID = "0198ca25-1111-7000-8000-000000000006"
        const val MEDIA_ID = "0198ca25-1111-7000-8000-000000000007"
    }
}
