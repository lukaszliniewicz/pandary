package io.github.lukaszliniewicz.pandary.ui.screens

import io.github.lukaszliniewicz.pandary.printing.LabelPreviewKey
import io.github.lukaszliniewicz.pandary.printing.PrinterGeometry
import io.github.lukaszliniewicz.pandary.printing.PrinterImagePipeline
import io.github.lukaszliniewicz.pandary.printing.PrinterModel
import io.github.lukaszliniewicz.pandary.printing.PrinterProfileRecord
import io.github.lukaszliniewicz.pandary.printing.PrinterProtocol
import io.github.lukaszliniewicz.pandary.printing.PrinterTransport
import io.github.lukaszliniewicz.pandary.ui.LabelPreviewState
import io.github.lukaszliniewicz.pandary.ui.forProfile
import io.github.lukaszliniewicz.pandary.ui.labelPreviewKey
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Test

class LabelPreviewStateTest {
    @Test
    fun previewKeySeparatesPrintersAndPinnedTemplateRevisions() {
        val printer = profile("p1", "standard", 1)
        val otherPrinter = profile("p2", "standard", 1)
        val otherTemplate = profile("p1", "standard", 2)

        assertEquals(LabelPreviewKey("p1", "standard", 1), printer.labelPreviewKey())
        assertNotEquals(printer.labelPreviewKey(), otherPrinter.labelPreviewKey())
        assertNotEquals(printer.labelPreviewKey(), otherTemplate.labelPreviewKey())
    }

    @Test
    fun preparingAndFailedStatesOnlyMatchTheirOwnPrinterAndTemplate() {
        val key = LabelPreviewKey("p1", "custom", 2)
        val profile = profile("p1", "custom", 2)
        val preparing: LabelPreviewState = LabelPreviewState.Preparing(key)

        assertSame(preparing, preparing.forProfile(profile))
        assertNull(preparing.forProfile(profile("p2", "custom", 2)))
        assertNull(preparing.forProfile(profile("p1", "custom", 3)))
        assertNull(preparing.forProfile(profile("p1", "standard", 2)))
        assertNull(LabelPreviewState.Idle.forProfile(profile))

        val failed: LabelPreviewState = LabelPreviewState.Failed(key)
        assertSame(failed, failed.forProfile(profile))
        assertNull(failed.forProfile(profile("p2", "custom", 2)))
    }

    private fun profile(id: String, templateKey: String, templateRevision: Int) =
        PrinterProfileRecord(
            id = id,
            displayName = "Printer $id",
            model = PrinterModel(
                key = "pd01_v5g",
                displayName = "PD01",
                vendor = "generic",
                androidSupport = "verified",
                protocol = PrinterProtocol(family = "v5g"),
                transport = PrinterTransport(kind = "ble"),
                geometry = PrinterGeometry(
                    dpi = 203,
                    headWidthDots = 384,
                    printableWidthDots = 384,
                    leftOffsetDots = 0,
                ),
                imagePipeline = PrinterImagePipeline(encoding = "raster"),
            ),
            media = null,
            template = io.github.lukaszliniewicz.pandary.printing.LabelTemplateSpecification(),
            simulationOnly = true,
            resolvedSupportTier = "verified",
            experimentalPhysicalPrintingEnabled = false,
            canEnableExperimentalPhysicalPrinting = false,
            isDefault = true,
            lastTestStatus = "untested",
            lastTestedAt = null,
            templateKey = templateKey,
            templateRevision = templateRevision,
        )
}
