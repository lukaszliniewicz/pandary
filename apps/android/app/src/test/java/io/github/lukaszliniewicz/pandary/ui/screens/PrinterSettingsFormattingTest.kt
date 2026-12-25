package io.github.lukaszliniewicz.pandary.ui.screens

import io.github.lukaszliniewicz.pandary.printing.LabelDocument
import io.github.lukaszliniewicz.pandary.printing.LabelTemplateSpecification
import io.github.lukaszliniewicz.pandary.printing.PrintAttemptRecord
import io.github.lukaszliniewicz.pandary.printing.PrintJobRecord
import io.github.lukaszliniewicz.pandary.printing.PrinterBindingRecord
import io.github.lukaszliniewicz.pandary.printing.PrinterGeometry
import io.github.lukaszliniewicz.pandary.printing.PrinterImagePipeline
import io.github.lukaszliniewicz.pandary.printing.PrinterJson
import io.github.lukaszliniewicz.pandary.printing.PrinterMediaPreset
import io.github.lukaszliniewicz.pandary.printing.PrinterModel
import io.github.lukaszliniewicz.pandary.printing.PrinterProfileRecord
import io.github.lukaszliniewicz.pandary.printing.PrinterProtocol
import io.github.lukaszliniewicz.pandary.printing.PrinterTransport
import java.time.Instant
import java.time.ZoneId
import java.time.ZoneOffset
import kotlinx.serialization.encodeToString
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class PrinterSettingsFormattingTest {
    @Test
    fun mediaSummaryNamesTheSizeAndWhetherItIsARoll() {
        assertEquals(
            "48 × 30 mm roll",
            mediaSummary(media(widthMm = 48.0, heightMm = 30.0, mediaType = "continuous")),
        )
        assertEquals(
            "50 × 30 mm label",
            mediaSummary(media(widthMm = 50.0, heightMm = 30.0, mediaType = "gap")),
        )
        assertEquals(
            "12.5 × 109 mm label",
            mediaSummary(media(widthMm = 12.5, heightMm = 109.0, mediaType = "gap")),
        )
        assertNull(mediaSummary(null))
    }

    @Test
    fun printerEntriesMergeEachBindingWithItsProfileAndKeepTheLeftovers() {
        val entries = printerEntries(
            bindings = listOf(
                binding(id = "b1", profileId = "p1"),
                binding(id = "b2", profileId = null),
            ),
            profiles = listOf(profile(id = "p1"), profile(id = "p2")),
        )

        assertEquals(listOf("b1", "b2", "profile-p2"), entries.map { it.key })
        assertEquals("p1", entries[0].profile?.id)
        assertNull(entries[1].profile)
        assertEquals("p2", entries[2].profile?.id)
        assertNull(entries[2].binding)
    }

    @Test
    fun printerStateSaysWhatIsMissingBeforeWhatIsMerelyUnready() {
        val paired = binding()
        val inspected = binding(inspectionStatus = "inspected")
        assertEquals("No setup", printerStateLabel(null, null))
        assertEquals("Not paired", printerStateLabel(profile(), null))
        assertEquals(
            "Inspecting",
            printerStateLabel(null, binding(inspectionStatus = "inspecting")),
        )
        assertEquals(
            "Failed",
            printerStateLabel(null, binding(inspectionStatus = "failed")),
        )
        assertEquals("No settings", printerStateLabel(null, inspected))
        assertEquals("Not inspected", printerStateLabel(profile(), paired))
        assertEquals("Not ready", printerStateLabel(profile(simulationOnly = true), inspected))
        assertEquals("Ready", printerStateLabel(profile(simulationOnly = false), inspected))
    }

    @Test
    fun supportLabelReplacesTheShoutedBanner() {
        assertEquals("Tested model", supportLabel("verified"))
        assertEquals("Experimental driver", supportLabel("experimental"))
        assertEquals("Simulation only", supportLabel("unknown"))
    }

    @Test
    fun labelTitlePrefersTheNamedPlaceOverTheJobCode() {
        assertEquals("Box usb cables", labelTitle(job(labelName = "Box usb cables")))
        assertEquals("Test label", labelTitle(job(kind = "test", labelName = null)))
        assertEquals("Not named yet", labelTitle(job(labelName = "  ")))
        assertEquals("Not named yet", labelTitle(job(labelName = "Unnamed item")))
    }

    @Test
    fun jobStateTurnsAssumedIntoPlainWords() {
        assertEquals(
            "Sent (unconfirmed)",
            jobStateLabel(
                job(state = "printed", attempts = listOf(attempt(confidence = "assumed"))),
            ),
        )
        assertEquals(
            "Printed",
            jobStateLabel(
                job(state = "printed", attempts = listOf(attempt(confidence = "confirmed"))),
            ),
        )
        assertEquals(
            "Simulated",
            jobStateLabel(
                job(
                    state = "printed",
                    attempts = listOf(attempt(confidence = "assumed", driverKey = "simulator")),
                ),
            ),
        )
        assertEquals("Waiting", jobStateLabel(job(state = "queued")))
        assertEquals("Needs attention", jobStateLabel(job(state = "needs_attention")))
        assertEquals("Printing", jobStateLabel(job(state = "sending")))
        assertEquals("odd state", jobStateLabel(job(state = "odd_state")))
    }

    @Test
    fun confidenceLabelIsReadable() {
        assertEquals("Sent (unconfirmed)", confidenceLabel("assumed"))
        assertEquals("Confirmed", confidenceLabel("confirmed"))
        assertEquals("Nothing confirmed", confidenceLabel("none"))
        assertEquals("partial", confidenceLabel("partial"))
    }

    @Test
    fun attemptsAreCountedInEnglish() {
        assertEquals("No attempts", attemptsLabel(0))
        assertEquals("1 attempt", attemptsLabel(1))
        assertEquals("3 attempts", attemptsLabel(3))
    }

    @Test
    fun labelTimeKeepsTodayAndYesterdayButDropsOldTimes() {
        val now = Instant.parse("2026-12-20T10:00:00Z").toEpochMilli()
        assertEquals(
            "Today, 09:15",
            formatLabelTime(
                Instant.parse("2026-12-20T09:15:00Z").toEpochMilli(),
                now,
                ZoneOffset.UTC,
            ),
        )
        assertEquals(
            "Yesterday, 23:05",
            formatLabelTime(
                Instant.parse("2026-12-19T23:05:00Z").toEpochMilli(),
                now,
                ZoneOffset.UTC,
            ),
        )
        assertEquals(
            "3 Mar, 08:07",
            formatLabelTime(
                Instant.parse("2026-03-03T08:07:00Z").toEpochMilli(),
                now,
                ZoneOffset.UTC,
            ),
        )
        assertEquals(
            "28 Dec 2025",
            formatLabelTime(
                Instant.parse("2025-12-28T20:00:00Z").toEpochMilli(),
                now,
                ZoneId.of("Europe/Warsaw"),
            ),
        )
    }

    private fun media(widthMm: Double, heightMm: Double?, mediaType: String) = PrinterMediaPreset(
        key = "media",
        name = "Media",
        vendor = "generic",
        mediaType = mediaType,
        shape = "rectangle",
        widthMm = widthMm,
        heightMm = heightMm,
        rotation = "none",
    )

    private fun model(key: String = "pd01_v5g", displayName: String = "PD01") = PrinterModel(
        key = key,
        displayName = displayName,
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
    )

    private fun profile(id: String = "p1", simulationOnly: Boolean = false) = PrinterProfileRecord(
        id = id,
        displayName = "cat",
        model = model(),
        media = media(widthMm = 48.0, heightMm = 30.0, mediaType = "continuous"),
        template = LabelTemplateSpecification(),
        simulationOnly = simulationOnly,
        resolvedSupportTier = "verified",
        experimentalPhysicalPrintingEnabled = false,
        canEnableExperimentalPhysicalPrinting = false,
        isDefault = true,
        lastTestStatus = "passed",
        lastTestedAt = null,
    )

    private fun binding(
        id: String = "b1",
        profileId: String? = "p1",
        inspectionStatus: String = "not_inspected",
    ) = PrinterBindingRecord(
        id = id,
        profileId = profileId,
        transport = "ble",
        deviceAddress = "AA:BB:CC:DD:EE:BB",
        displayName = "PD01",
        associationId = 1,
        bondState = 12,
        inspectionStatus = inspectionStatus,
        candidateModels = emptyList(),
        serviceCount = 3,
        fingerprint = "03affa63282d",
        lastError = null,
        lastSeenAt = null,
    )

    private fun job(
        id: String = "j1",
        kind: String = "label",
        state: String = "printed",
        labelName: String? = "Box usb cables",
        attempts: List<PrintAttemptRecord> = emptyList(),
    ) = PrintJobRecord(
        id = id,
        kind = kind,
        state = state,
        documentSnapshotJson = PrinterJson.format.encodeToString(
            LabelDocument(
                labelId = null,
                payload = "P",
                humanCode = "06H6P-P2ZTX-W",
                name = labelName,
                kind = kind,
            ),
        ),
        profileName = "cat",
        attemptCount = attempts.size,
        lastErrorDetail = null,
        createdAt = 0L,
        physicalReady = false,
        physicalSupportTier = null,
        attempts = attempts,
    )

    private fun attempt(
        sequence: Int = 1,
        confidence: String = "assumed",
        driverKey: String = "v5g",
    ) = PrintAttemptRecord(
        id = "a$sequence",
        sequence = sequence,
        state = "printed",
        driverKey = driverKey,
        bytesSent = 13365,
        completionConfidence = confidence,
        errorDetail = null,
        diagnosticsJson = "{}",
    )
}
