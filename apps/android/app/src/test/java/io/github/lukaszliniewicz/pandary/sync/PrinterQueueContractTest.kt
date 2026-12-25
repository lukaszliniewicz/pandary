package io.github.lukaszliniewicz.pandary.sync

import io.github.lukaszliniewicz.pandary.printing.PrinterJson
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class PrinterQueueContractTest {
    @Test
    fun mobileAuthenticationContractIncludesRotatingRefreshCredentials() {
        val value = PrinterJson.format.decodeFromString<MobileAuthResponse>(
            """
            {
              "account": {
                "id": "0198d903-704d-7a00-a062-41df48cc9501",
                "email": "owner@example.test",
                "display_name": "Owner",
                "must_change_password": false
              },
              "workspace": {
                "id": "0198d903-704d-7a00-a062-41df48cc9502",
                "name": "Home",
                "slug": "home"
              },
              "expires_at": "2026-08-04T10:05:00Z",
              "refresh_expires_at": "2026-09-03T10:00:00Z",
              "role": "owner",
              "access_token": "short-access",
              "refresh_token": "rotating-refresh",
              "token_type": "bearer"
            }
            """.trimIndent(),
        )

        assertEquals("short-access", value.accessToken)
        assertEquals("rotating-refresh", value.refreshToken)
        assertEquals("2026-09-03T10:00:00Z", value.refreshExpiresAt)
        assertEquals("owner", value.role)
        assertFalse(value.account.mustChangePassword)
    }

    @Test
    fun claimedJobContractDecodesFrozenSnapshotsAndLease() {
        val value = PrinterJson.format.decodeFromString<List<RemoteClaimedPrintJob>>(
            """
            [{
              "job": {
                "id": "0198d903-704d-7a00-a062-41df48cc95e5",
                "label_id": null,
                "printer_profile_id": "0198d903-704d-7a00-a062-41df48cc95e6",
                "target_agent_id": "0198d903-704d-7a00-a062-41df48cc95e7",
                "client_operation_id": "0198d903-704d-7a00-a062-41df48cc95e8",
                "kind": "test",
                "copies": 1,
                "state": "claimed",
                "document_snapshot": {"schema_version": 1, "human_code": "TEST"},
                "template_snapshot": {"key": "standard", "specification": {"layout": "adaptive"}},
                "media_snapshot": {"key": "custom-40x12", "width_mm": 40, "height_mm": 12},
                "profile_snapshot": {"driver_key": "niimbot:d11"},
                "content_sha256": "abc123",
                "attempt_count": 0,
                "printed_at": null,
                "last_error_code": null,
                "last_error_detail": null,
                "created_at": "2026-08-04T10:00:00Z",
                "updated_at": "2026-08-04T10:00:01Z"
              },
              "lease_token": "7199192c-9787-4735-b289-ed7691cb446e",
              "lease_expires_at": "2026-08-04T10:05:01Z"
            }]
            """.trimIndent(),
        ).single()

        assertEquals("niimbot:d11", value.job.profileSnapshot["driver_key"]?.jsonPrimitive?.content)
        assertEquals("7199192c-9787-4735-b289-ed7691cb446e", value.leaseToken)
        assertEquals(1, value.job.copies)
    }

    @Test
    fun serverTemplateWrapperStoresOnlyImmutableSpecification() {
        val wrapped = PrinterJson.format.parseToJsonElement(
            """{"key":"standard","revision":2,"specification":{"layout":"adaptive","margins_mm":1.0}}""",
        ) as JsonObject

        val normalized = normalizeRemoteTemplate(wrapped)

        assertEquals("adaptive", normalized["layout"]?.jsonPrimitive?.content)
        assertFalse("specification" in normalized)
    }

    @Test
    fun customMediaGainsOnlyTheRendererDefaultMissingFromServerSnapshot() {
        val custom = PrinterJson.format.parseToJsonElement(
            """{"source":"custom","key":"d11-40x12","name":"40 x 12 mm","media_type":"die_cut","shape":"rectangle","width_mm":40.0,"height_mm":12.0,"rotation":"landscape"}""",
        ) as JsonObject

        val normalized = normalizeRemoteMedia(custom)

        assertEquals("custom", normalized["vendor"]?.jsonPrimitive?.content)
        assertEquals("d11-40x12", normalized["key"]?.jsonPrimitive?.content)
        assertTrue("source" in normalized)
    }

    @Test
    fun localCompletionEvidenceMapsToServerVocabularyConservatively() {
        assertEquals("printer_ack", serverCompletionConfidence("confirmed"))
        assertEquals("printer_ack", serverCompletionConfidence("printer_ack"))
        assertEquals("transport_ack", serverCompletionConfidence("transport_ack"))
        assertEquals("assumed", serverCompletionConfidence("assumed"))
        assertEquals("none", serverCompletionConfidence("unknown"))
        assertEquals("none", serverCompletionConfidence("anything-new"))
    }
}
