package io.github.lukaszliniewicz.pandary.ui.screens

import io.github.lukaszliniewicz.pandary.printing.LabelTemplateSpecification
import io.github.lukaszliniewicz.pandary.printing.PrinterBindingRecord
import io.github.lukaszliniewicz.pandary.printing.PrinterGeometry
import io.github.lukaszliniewicz.pandary.printing.PrinterImagePipeline
import io.github.lukaszliniewicz.pandary.printing.PrinterModel
import io.github.lukaszliniewicz.pandary.printing.PrinterProfileRecord
import io.github.lukaszliniewicz.pandary.printing.PrinterProtocol
import io.github.lukaszliniewicz.pandary.printing.PrinterTransport
import io.github.lukaszliniewicz.pandary.printing.PrintingSnapshot
import io.github.lukaszliniewicz.pandary.sync.PrinterServerState
import org.junit.Assert.assertEquals
import org.junit.Test

class SettingsHubPresentationTest {
    @Test
    fun printerRowNamesTheDefaultPrinterAndItsReadiness() {
        val snapshot = snapshot(
            profiles = listOf(profile(id = "printer-1", name = "cat", model = "PD01")),
            bindings = listOf(
                binding(profileId = "printer-1", inspectionStatus = "inspected"),
            ),
        )

        assertEquals("cat (PD01) · Ready", printerAccountSummary(snapshot))
    }

    @Test
    fun printerRowSaysWhenTheDeviceNeedsAttention() {
        val snapshot = snapshot(
            profiles = listOf(profile(id = "printer-1", name = "cat", model = "PD01")),
            bindings = listOf(
                binding(
                    profileId = "printer-1",
                    inspectionStatus = "inspected",
                    lastError = "The printer did not answer",
                ),
            ),
        )

        assertEquals("cat (PD01) · Needs attention", printerAccountSummary(snapshot))
    }

    @Test
    fun printerRowKnowsWhenNothingIsSetUp() {
        assertEquals("No printer set up", printerAccountSummary(snapshot()))
    }

    @Test
    fun accountRowMirrorsTheRealConnectionState() {
        assertEquals("Not signed in", serverAccountSummary(PrinterServerState()))
        assertEquals(
            "Signed in as member@example.test · Garage",
            serverAccountSummary(
                PrinterServerState(
                    status = "connected",
                    authenticated = true,
                    accountEmail = "member@example.test",
                    workspaceName = "Garage",
                ),
            ),
        )
        assertEquals(
            "Signed in as member@example.test · Garage · can’t reach the server",
            serverAccountSummary(
                PrinterServerState(
                    status = "offline",
                    authenticated = true,
                    accountEmail = "member@example.test",
                    workspaceName = "Garage",
                    lastError = "Unable to reach the server",
                ),
            ),
        )
    }

    @Test
    fun aSignedInSyncFailureDoesNotClaimTheAccountIsOffline() {
        val signedIn = PrinterServerState(
            status = "offline",
            authenticated = true,
            accountEmail = "member@example.test",
            lastError = "Active label template revision not found",
        )

        assertEquals("Sync issue", serverConnectionStatus(signedIn))
        assertEquals(
            "Offline",
            serverConnectionStatus(PrinterServerState(status = "offline")),
        )
        assertEquals(
            "Needs attention",
            serverConnectionStatus(PrinterServerState(status = "error")),
        )
        assertEquals(
            "Connected",
            serverConnectionStatus(PrinterServerState(status = "connected")),
        )
        assertEquals(
            "Password needed",
            serverConnectionStatus(PrinterServerState(status = "password_change_required")),
        )
    }

    @Test
    fun aboutLineShowsTheVersionAndBuild() {
        assertEquals("Pandary 0.2.0-alpha.1 (build 2)", aboutVersionLine("0.2.0-alpha.1", 2))
    }

    private fun snapshot(
        profiles: List<PrinterProfileRecord> = emptyList(),
        bindings: List<PrinterBindingRecord> = emptyList(),
    ) = PrintingSnapshot(
        catalogueRevision = "catalogue-r0",
        catalogueModels = emptyList(),
        catalogueMediaPresets = emptyList(),
        profiles = profiles,
        bindings = bindings,
        jobs = emptyList(),
    )

    private fun profile(id: String, name: String, model: String) = PrinterProfileRecord(
        id = id,
        displayName = name,
        model = PrinterModel(
            key = "test",
            displayName = model,
            vendor = "Pandary",
            androidSupport = "verified",
            protocol = PrinterProtocol("test"),
            transport = PrinterTransport("ble"),
            geometry = PrinterGeometry(203, 384, 384, 0),
            imagePipeline = PrinterImagePipeline("packed_1bpp"),
        ),
        media = null,
        template = LabelTemplateSpecification(),
        simulationOnly = false,
        resolvedSupportTier = null,
        experimentalPhysicalPrintingEnabled = false,
        canEnableExperimentalPhysicalPrinting = false,
        isDefault = true,
        lastTestStatus = "untested",
        lastTestedAt = null,
    )

    private fun binding(profileId: String, inspectionStatus: String, lastError: String? = null) =
        PrinterBindingRecord(
            id = "binding-1",
            profileId = profileId,
            transport = "ble",
            deviceAddress = "00:00:00:00:00:00",
            displayName = "Cat printer",
            associationId = 1,
            bondState = 12,
            inspectionStatus = inspectionStatus,
            candidateModels = emptyList(),
            serviceCount = 2,
            fingerprint = null,
            lastError = lastError,
            lastSeenAt = null,
        )
}
