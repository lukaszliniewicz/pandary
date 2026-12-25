package io.github.lukaszliniewicz.pandary.printing

import kotlinx.serialization.encodeToString
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class PrintingModelsTest {
    @Test
    fun lazyJobRecordExposesTheSameDocumentFieldsAsEagerDecoding() {
        val documentJson = PrinterJson.format.encodeToString(
            LabelDocument(
                labelId = "label-1",
                payload = "payload",
                humanCode = "ABCD-1234",
                name = "Spare cables",
                kind = "Box",
            ),
        )
        val job = PrintJobRecord(
            id = "job-1",
            kind = "label",
            state = "printed",
            documentSnapshotJson = documentJson,
            profileName = "printer",
            attemptCount = 1,
            lastErrorDetail = null,
            createdAt = 1L,
            physicalReady = true,
            physicalSupportTier = "verified",
            attempts = emptyList(),
        )

        assertEquals("ABCD-1234", job.humanCode)
        assertEquals("Spare cables", job.labelName)
    }

    @Test
    fun lazyJobRecordMatchesLegacyFallbacksForUnusableSnapshots() {
        val job = PrintJobRecord(
            id = "job-1",
            kind = "label",
            state = "printed",
            documentSnapshotJson = "{not-json",
            profileName = null,
            attemptCount = 0,
            lastErrorDetail = null,
            createdAt = 1L,
            physicalReady = false,
            physicalSupportTier = null,
            attempts = emptyList(),
        )

        assertEquals("", job.humanCode)
        assertNull(job.labelName)
    }

    @Test
    fun lazyAttemptRecordDecodesReportedOutcomeAndQrReadability() {
        val attempt = PrintAttemptRecord(
            id = "attempt-1",
            sequence = 1,
            state = "printed",
            driverKey = "driver",
            bytesSent = 100,
            completionConfidence = "confirmed",
            errorDetail = null,
            diagnosticsJson = """{"user_reported_outcome":"success","qr_readable":"true"}""",
        )

        assertEquals("success", attempt.userReportedOutcome)
        assertEquals(true, attempt.qrReadable)
    }
}
