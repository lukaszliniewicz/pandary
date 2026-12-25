package io.github.lukaszliniewicz.pandary.sync

import io.github.lukaszliniewicz.pandary.domain.OutboxOperation
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Test

class AppendEvidenceConflictTest {
    @Test
    fun keepMineRequeuesWhileTheRecordCanStillReceiveEvidence() {
        assertEquals(
            AppendConflictDisposition.Retry,
            appendConflictDisposition(
                keepLocal = true,
                targetExists = true,
                targetArchived = false,
                targetDeleted = false,
            ),
        )
    }

    @Test
    fun keepMineFailsVisiblyWhenTheRecordIsArchivedOrDeleted() {
        assertEquals(
            AppendConflictDisposition.TargetUnavailable,
            appendConflictDisposition(
                keepLocal = true,
                targetExists = true,
                targetArchived = true,
                targetDeleted = false,
            ),
        )
        assertEquals(
            AppendConflictDisposition.TargetUnavailable,
            appendConflictDisposition(
                keepLocal = true,
                targetExists = true,
                targetArchived = false,
                targetDeleted = true,
            ),
        )
    }

    @Test
    fun keepMineFailsVisiblyWhenTheRecordIsGone() {
        assertEquals(
            AppendConflictDisposition.TargetMissing,
            appendConflictDisposition(
                keepLocal = true,
                targetExists = false,
                targetArchived = false,
                targetDeleted = false,
            ),
        )
    }

    @Test
    fun useServerDiscardsOnlyTheQueuedAppendInEveryTargetState() {
        listOf(
            Triple(true, false, false),
            Triple(true, true, false),
            Triple(true, false, true),
            Triple(false, false, false),
        ).forEach { (exists, archived, deleted) ->
            assertEquals(
                AppendConflictDisposition.Discard,
                appendConflictDisposition(
                    keepLocal = false,
                    targetExists = exists,
                    targetArchived = archived,
                    targetDeleted = deleted,
                ),
            )
        }
    }

    @Test
    fun anAppendIsGatedByItsRecordNotByTheLocalCaptureIdentity() {
        val target = resolveQueuedNodeTarget(
            operation = OutboxOperation.AppendObservation,
            aggregateId = CAPTURE_ID,
            appendPayload = appendPayload(),
        )

        assertEquals(NODE_ID, target?.nodeId)
        assertEquals(CAPTURE_ID, target?.supplementCaptureId)
    }

    @Test
    fun aSupplementMediaUploadIsGatedByItsRecordBeforeAnyBytesAreSent() {
        val target = resolveQueuedNodeTarget(
            operation = OutboxOperation.UploadMedia,
            aggregateId = MEDIA_ID,
            supplementMediaCaptureId = CAPTURE_ID,
            supplementMediaTargetNodeId = NODE_ID,
        )

        assertEquals(NODE_ID, target?.nodeId)
        assertEquals(CAPTURE_ID, target?.supplementCaptureId)
        assertNull(
            resolveQueuedNodeTarget(
                operation = OutboxOperation.UploadMedia,
                aggregateId = MEDIA_ID,
            ),
        )
    }

    @Test
    fun ordinaryNodeMutationsKeepAggregatingOnTheirOwnNode() {
        assertEquals(
            NODE_ID,
            resolveQueuedNodeTarget(OutboxOperation.EditNode, NODE_ID)?.nodeId,
        )
        assertNull(resolveQueuedNodeTarget(OutboxOperation.PrintLabel, NODE_ID))
    }

    @Test
    fun acknowledgementMismatchesAreIrreconcilableNotRetryable() {
        val request = appendRequest(mediaAssetIds = listOf(MEDIA_ID))

        assertThrows(AppendEvidenceMismatchException::class.java) {
            detail(request).copy(id = CAPTURE_ID).requireAppendAcknowledgement(NODE_ID, request)
        }
        assertThrows(AppendEvidenceMismatchException::class.java) {
            detail(request.copy(mediaAssetIds = emptyList()))
                .requireAppendAcknowledgement(NODE_ID, request)
        }
        assertThrows(AppendEvidenceMismatchException::class.java) {
            detail(request).copy(observations = emptyList())
                .requireAppendAcknowledgement(NODE_ID, request)
        }
        // The valid acknowledgement still passes both this check and the classifier.
        detail(request).requireAppendAcknowledgement(NODE_ID, request)
        assertEquals(
            DeferredSyncOutcome.Failed,
            deferredOutcome(AppendEvidenceMismatchException("x", "mismatch")),
        )
    }

    @Test
    fun transientAppendFailuresStayRetryableWhileTerminalOnesDoNot() {
        assertEquals(
            DeferredSyncOutcome.Retrying,
            deferredOutcome(IllegalArgumentException("Added evidence has not finished uploading.")),
        )
        assertEquals(
            DeferredSyncOutcome.Retrying,
            deferredOutcome(PandaryApiException(503, "Try again later")),
        )
        assertEquals(
            DeferredSyncOutcome.Conflict,
            deferredOutcome(PandaryApiException(409, "Node is archived")),
        )
        assertEquals(
            DeferredSyncOutcome.Failed,
            deferredOutcome(PandaryApiException(404, "Record is gone")),
        )
    }

    @Test
    fun onlyAnOutageRetriesWithoutLimit() {
        val guard = IllegalArgumentException("Added evidence has not finished uploading.")
        assertEquals(
            DeferredSyncOutcome.Retrying,
            deferredOutcome(guard, attempt = MAX_UNEXPLAINED_RETRIES - 1),
        )
        assertEquals(
            DeferredSyncOutcome.Failed,
            deferredOutcome(guard, attempt = MAX_UNEXPLAINED_RETRIES),
        )
        listOf(
            java.io.IOException("Connection reset"),
            PandaryApiException(503, "Try again later"),
            PandaryApiException(429, "Slow down"),
        ).forEach { outage ->
            assertEquals(
                DeferredSyncOutcome.Retrying,
                deferredOutcome(outage, attempt = MAX_UNEXPLAINED_RETRIES * 10),
            )
        }
    }

    private fun appendPayload() = AppendObservationOperationPayload(
        captureId = CAPTURE_ID,
        nodeId = NODE_ID,
        authorityKey = "authority",
        observationId = OBSERVATION_ID,
        rawUserText = "  exact raw text  ",
        mediaUploadIds = listOf(MEDIA_ID),
        capturedAt = "2026-10-12T10:00:00Z",
        processingIntent = "none",
    )

    private fun appendRequest(mediaAssetIds: List<String>) = NodeObservationAppendRequest(
        observationId = OBSERVATION_ID,
        clientOperationId = OPERATION_ID,
        rawUserText = "  exact raw text  ",
        mediaAssetIds = mediaAssetIds,
        capturedAt = "2026-10-12T10:00:00Z",
    )

    private fun detail(request: NodeObservationAppendRequest) = RemoteNodeDetail(
        id = NODE_ID,
        parentId = null,
        kind = RemoteNodeKind("item", "Item"),
        provisionalName = "Glasses",
        description = null,
        recordState = "ready",
        version = 5,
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
        createdAt = "2026-10-12T10:00:00Z",
        updatedAt = "2026-10-12T10:00:00Z",
        archivedAt = null,
    )

    private companion object {
        const val NODE_ID = "0198ca25-1111-7000-8000-000000000004"
        const val OBSERVATION_ID = "0198ca25-1111-7000-8000-000000000005"
        const val OPERATION_ID = "0198ca25-1111-7000-8000-000000000006"
        const val MEDIA_ID = "0198ca25-1111-7000-8000-000000000007"
        const val CAPTURE_ID = "0198ca25-1111-7000-8000-000000000008"
    }
}
