package io.github.lukaszliniewicz.pandary.printing

import io.github.lukaszliniewicz.pandary.data.local.PrinterProfileEntity
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.encodeToString
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Test

class PrintJobSnapshotTest {
    private val document = LabelDocument(
        labelId = "label-1",
        payload = "payload",
        humanCode = "ABCD-1234",
        code = "R-0042",
        name = "Spare cables",
        kind = "Box",
        breadcrumb = listOf("Workshop", "Shelf 3"),
    )

    @Test
    fun reprintUsesTheCurrentProfileMediaAndTemplateAndKeepsTheLabelContent() {
        val oldMedia = media("small", 30.0)
        val oldTemplate = LabelTemplateSpecification(marginsMm = 1.0)
        val finished = composePrintJob(
            workspaceId = "ws",
            id = "job-1",
            clientOperationId = "op-1",
            labelId = "label-1",
            profile = profile(version = 2),
            driverKey = "driver",
            media = oldMedia,
            template = oldTemplate,
            document = document,
            kind = "label",
            now = 10L,
        ).copy(state = "printed", printedAt = 11L, attemptCount = 1)

        val newMedia = media("large", 50.0)
        val newTemplate = LabelTemplateSpecification(marginsMm = 2.5, orientation = "landscape")
        val reprint = composeReprintJob(
            previous = finished,
            newId = "job-2",
            newClientOperationId = "op-2",
            profile = profile(version = 5),
            driverKey = "driver",
            media = newMedia,
            template = newTemplate,
            now = 20L,
        )

        assertEquals(
            newMedia,
            PrinterJson.format.decodeFromString<PrinterMediaPreset>(reprint.mediaSnapshotJson),
        )
        assertEquals(
            newTemplate,
            PrinterJson.format.decodeFromString<LabelTemplateSpecification>(
                reprint.templateSnapshotJson,
            ),
        )
        assertEquals(PrinterJson.format.encodeToString(document), reprint.documentSnapshotJson)
        assertEquals("label-1", reprint.labelId)
        assertEquals("label", reprint.kind)
        assertEquals("job-2", reprint.id)
        assertEquals("op-2", reprint.clientOperationId)
        assertEquals("queued", reprint.state)
        assertEquals(0, reprint.attemptCount)
        assertNull(reprint.printedAt)
        assertNotEquals(finished.mediaSnapshotJson, reprint.mediaSnapshotJson)
        assertNotEquals(finished.templateSnapshotJson, reprint.templateSnapshotJson)
        assertNotEquals(finished.profileSnapshotJson, reprint.profileSnapshotJson)
        assertNotEquals(finished.contentSha256, reprint.contentSha256)
    }

    @Test
    fun policyCopiesApplyAndCoerceToTheDriverRangeAndYieldToAChosenCount() {
        assertEquals(3, resolveLocalPrintCopies(null, "3"))
        assertEquals(2, resolveLocalPrintCopies(2, "3"))
        assertEquals(1, resolveLocalPrintCopies(null, "0"))
        assertEquals(100, resolveLocalPrintCopies(null, "101"))
        assertEquals(1, resolveLocalPrintCopies(null, "not-a-number"))
        assertEquals(1, resolveLocalPrintCopies(null, null))
        assertEquals(1, resolveLocalPrintCopies(0, "3"))
        assertEquals(100, resolveLocalPrintCopies(1000, "3"))
    }

    @Test
    fun composedJobsKeepTheChosenCopiesAndReprintsCanUseTheNewPolicy() {
        val job = composePrintJob(
            workspaceId = "ws",
            id = "job-3",
            clientOperationId = "op-3",
            labelId = "label-1",
            profile = profile(version = 2),
            driverKey = "driver",
            media = media("small", 30.0),
            template = LabelTemplateSpecification(),
            document = document,
            kind = "label",
            now = 10L,
            copies = 3,
        )

        assertEquals(3, job.copies)

        val reprint = composeReprintJob(
            previous = job,
            newId = "job-4",
            newClientOperationId = "op-4",
            profile = profile(version = 2),
            driverKey = "driver",
            media = media("small", 30.0),
            template = LabelTemplateSpecification(),
            now = 20L,
            copies = 5,
        )
        assertEquals(5, reprint.copies)
    }

    @Test
    fun reprintWithoutAnExplicitCountRepeatsTheOriginalCopies() {
        val original = composePrintJob(
            workspaceId = "ws",
            id = "job-5",
            clientOperationId = "op-5",
            labelId = "label-1",
            profile = profile(version = 2),
            driverKey = "driver",
            media = media("small", 30.0),
            template = LabelTemplateSpecification(),
            document = document,
            kind = "label",
            now = 10L,
            copies = 6,
        )

        val reprint = composeReprintJob(
            previous = original,
            newId = "job-6",
            newClientOperationId = "op-6",
            profile = profile(version = 2),
            driverKey = "driver",
            media = media("small", 30.0),
            template = LabelTemplateSpecification(),
            now = 20L,
        )

        assertEquals(6, reprint.copies)
    }

    private fun media(key: String, widthMm: Double) = PrinterMediaPreset(
        key = key,
        name = key,
        vendor = "Test",
        mediaType = "pre_cut",
        shape = "rectangle",
        widthMm = widthMm,
        heightMm = 30.0,
        rotation = "none",
    )

    private fun profile(version: Int) = PrinterProfileEntity(
        id = "profile-1",
        workspaceId = "ws",
        displayName = "Test printer",
        catalogModelKey = "niimbot_b1",
        catalogRevision = "test",
        mediaProfileId = null,
        catalogMediaKey = "small",
        assignedAgentId = null,
        defaultTemplateKey = "standard",
        defaultTemplateRevision = 1,
        settingOverridesJson = "{}",
        version = version,
        lifecycleState = "active",
        lastTestStatus = "untested",
        lastTestedAt = null,
        simulationOnly = true,
        syncState = "Synced",
        createdAt = 1L,
        updatedAt = 1L,
    )
}
