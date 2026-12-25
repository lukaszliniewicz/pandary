package io.github.lukaszliniewicz.pandary.sync

import io.github.lukaszliniewicz.pandary.printing.PrinterJson
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.encodeToString
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class CaptureRecoveryTransportContractTest {
    @Test
    fun requestCarriesProvenanceAndStableManifestWithoutLocalPathsOrProcessingOverride() {
        val request = CaptureRecoveryCreateRequest(
            sourceWorkspaceId = ID_1,
            sourceCaptureId = ID_2,
            manifestDigest = SHA,
            targetBatchId = ID_3,
            targetClientOperationId = ID_4,
            targetEntryId = ID_5,
            targetClientEntryId = ID_6,
            targetNodeId = ID_7,
            targetObservationId = ID_8,
            destinationNodeId = ID_9,
            kind = "mixed",
            provisionalName = "Recovered",
            note = "Keep this note",
            capturedAt = "2026-08-20T12:00:00Z",
            quantity = 2,
            media = listOf(
                CaptureRecoveryMediaRequest(
                    clientUploadId = ID_1,
                    expectedSha256 = SHA,
                    expectedSize = 12,
                    mimeType = "image/jpeg",
                ),
            ),
        )

        val encoded = PrinterJson.format.encodeToString(request)

        assertTrue(encoded.contains("\"source_workspace_id\""))
        assertTrue(encoded.contains("\"target_client_operation_id\""))
        assertTrue(encoded.contains("\"client_upload_id\""))
        assertFalse(encoded.contains("path"))
        assertFalse(encoded.contains("processing_intent"))
        assertFalse(encoded.contains("barcode_value"))
    }

    @Test
    fun responseDecodesExactReceiptAndOrderedManifestFields() {
        val response = PrinterJson.format.decodeFromString<RemoteCaptureRecoveryView>(
            """
            {
              "id":"$ID_9",
              "source_workspace_id":"$ID_1",
              "source_capture_id":"$ID_2",
              "manifest_digest":"$SHA",
              "target_batch_id":"$ID_3",
              "target_client_operation_id":"$ID_4",
              "target_entry_id":"$ID_5",
              "target_client_entry_id":"$ID_6",
              "target_node_id":"$ID_7",
              "target_observation_id":"$ID_8",
              "destination_node_id":"$ID_9",
              "expected_media_count":1,
              "media":[{"client_upload_id":"$ID_1","expected_sha256":"$SHA","expected_size":12,"mime_type":"image/jpeg"}],
              "attached_media_count":0,
              "state":"accepted",
              "accepted_at":"2026-08-20T12:00:00Z",
              "completed_at":null
            }
            """.trimIndent(),
        )

        assertEquals(ID_9, response.id)
        assertEquals("accepted", response.state)
        assertEquals(1, response.expectedMediaCount)
        assertEquals(ID_1, response.media.single().clientUploadId)
        assertEquals(SHA, response.media.single().expectedSha256)
    }

    private companion object {
        const val SHA = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
        const val ID_1 = "00000000-0000-4000-8000-000000000001"
        const val ID_2 = "00000000-0000-4000-8000-000000000002"
        const val ID_3 = "00000000-0000-4000-8000-000000000003"
        const val ID_4 = "00000000-0000-4000-8000-000000000004"
        const val ID_5 = "00000000-0000-4000-8000-000000000005"
        const val ID_6 = "00000000-0000-4000-8000-000000000006"
        const val ID_7 = "00000000-0000-4000-8000-000000000007"
        const val ID_8 = "00000000-0000-4000-8000-000000000008"
        const val ID_9 = "00000000-0000-4000-8000-000000000009"
    }
}
