package io.github.lukaszliniewicz.pandary.ui

import androidx.compose.ui.test.assertCountEquals
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.StateRestorationTester
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import io.github.lukaszliniewicz.pandary.printing.LabelPreviewKey
import io.github.lukaszliniewicz.pandary.printing.LabelTemplateSpecification
import io.github.lukaszliniewicz.pandary.printing.PrinterGeometry
import io.github.lukaszliniewicz.pandary.printing.PrinterImagePipeline
import io.github.lukaszliniewicz.pandary.printing.PrinterModel
import io.github.lukaszliniewicz.pandary.printing.PrinterProfileRecord
import io.github.lukaszliniewicz.pandary.printing.PrinterProtocol
import io.github.lukaszliniewicz.pandary.printing.PrinterTransport
import io.github.lukaszliniewicz.pandary.printing.PrintingSnapshot
import io.github.lukaszliniewicz.pandary.ui.LabelPreviewState
import io.github.lukaszliniewicz.pandary.ui.screens.PrinterSettingsScreen
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryTheme
import org.junit.Rule
import org.junit.Test

class PrinterSettingsScreenTest {
    @get:Rule
    val compose = createComposeRule()

    @Test
    fun emptyPrinterSetupKeepsActionsButOmitsTheLocalFirstIntroduction() {
        compose.setContent {
            PandaryTheme {
                PrinterSettingsScreen(
                    snapshot = PrintingSnapshot(
                        catalogueRevision = "catalogue-r0",
                        catalogueModels = emptyList(),
                        catalogueMediaPresets = emptyList(),
                        profiles = emptyList(),
                        bindings = emptyList(),
                        jobs = emptyList(),
                    ),
                    preview = LabelPreviewState.Idle,
                    onSaveProfile = { _, _, _, _ -> },
                    onPreview = {},
                    onSimulateTest = {},
                    onPrintTest = {},
                    onSimulateJob = {},
                    onPrintJob = {},
                    onReportPrintOutcome = { _, _, _ -> },
                    onRememberAssociation = { _, _ -> },
                    onInspectBinding = {},
                    onAssignBinding = { _, _ -> },
                    onSetExperimentalPrinting = { _, _ -> },
                    onForgetBinding = {},
                    onReprintLabel = {},
                    onMessage = {},
                )
            }
        }

        compose.onNodeWithText("Labels are local first").assertDoesNotExist()
        compose.onNodeWithText("catalogue-r0").assertDoesNotExist()
        compose.onNodeWithText("Server & account").assertDoesNotExist()
        compose.onNodeWithText("No printer yet").assertIsDisplayed()
        compose.onNodeWithText("Labels wait safely until a printer is ready.").assertIsDisplayed()
        compose.onNodeWithText("Recent labels").assertIsDisplayed()
        compose.onNodeWithText("No labels yet.").assertIsDisplayed()
        compose.onNodeWithText("Add printer").assertIsDisplayed()
        compose.onNodeWithText("Technical details").assertIsDisplayed()
    }

    @Test
    fun failedPreviewEndsThePreparingStateForItsPrinterAndTemplate() {
        val profile = profile(templateRevision = 1)
        compose.setContent {
            PandaryTheme {
                PrinterSettingsScreen(
                    snapshot = snapshot(profile),
                    preview = LabelPreviewState.Failed(LabelPreviewKey("p1", "standard", 1)),
                    onSaveProfile = { _, _, _, _ -> },
                    onPreview = {},
                    onSimulateTest = {},
                    onPrintTest = {},
                    onSimulateJob = {},
                    onPrintJob = {},
                    onReportPrintOutcome = { _, _, _ -> },
                    onRememberAssociation = { _, _ -> },
                    onInspectBinding = {},
                    onAssignBinding = { _, _ -> },
                    onSetExperimentalPrinting = { _, _ -> },
                    onForgetBinding = {},
                    onReprintLabel = {},
                    onMessage = {},
                )
            }
        }

        compose.onNodeWithText("Settings").performClick()

        compose
            .onNodeWithText("Could not prepare the label preview. Tap Preview to try again.")
            .assertIsDisplayed()
        compose.onNodeWithText("Preparing preview…").assertDoesNotExist()
    }

    @Test
    fun previewFromAnotherTemplateRevisionIsNotShownForThisPrinter() {
        val profile = profile(templateRevision = 1)
        compose.setContent {
            PandaryTheme {
                PrinterSettingsScreen(
                    snapshot = snapshot(profile),
                    preview = LabelPreviewState.Preparing(LabelPreviewKey("p1", "standard", 2)),
                    onSaveProfile = { _, _, _, _ -> },
                    onPreview = {},
                    onSimulateTest = {},
                    onPrintTest = {},
                    onSimulateJob = {},
                    onPrintJob = {},
                    onReportPrintOutcome = { _, _, _ -> },
                    onRememberAssociation = { _, _ -> },
                    onInspectBinding = {},
                    onAssignBinding = { _, _ -> },
                    onSetExperimentalPrinting = { _, _ -> },
                    onForgetBinding = {},
                    onReprintLabel = {},
                    onMessage = {},
                )
            }
        }

        compose.onNodeWithText("Settings").performClick()

        compose.onNodeWithText("Preparing preview…").assertDoesNotExist()
        compose
            .onNodeWithText("Could not prepare the label preview. Tap Preview to try again.")
            .assertDoesNotExist()
    }

    @Test
    fun rotatingThePhoneKeepsEditingTheSamePrinter() {
        val restoration = StateRestorationTester(compose)
        restoration.setContent {
            PandaryTheme {
                PrinterSettingsScreen(
                    snapshot = snapshot(profile(templateRevision = 1)),
                    preview = LabelPreviewState.Idle,
                    onSaveProfile = { _, _, _, _ -> },
                    onPreview = {},
                    onSimulateTest = {},
                    onPrintTest = {},
                    onSimulateJob = {},
                    onPrintJob = {},
                    onReportPrintOutcome = { _, _, _ -> },
                    onRememberAssociation = { _, _ -> },
                    onInspectBinding = {},
                    onAssignBinding = { _, _ -> },
                    onSetExperimentalPrinting = { _, _ -> },
                    onForgetBinding = {},
                    onReprintLabel = {},
                    onMessage = {},
                )
            }
        }
        compose.onNodeWithText("Settings").performClick()
        compose.onNodeWithText("Configure").performClick()

        restoration.emulateSavedInstanceStateRestore()

        // "Add label settings" is then only the button on the page, not the dialog's title.
        compose.onNodeWithText("Label settings").assertIsDisplayed()
        compose.onAllNodesWithText("Add label settings").assertCountEquals(1)
    }

    private fun snapshot(profile: PrinterProfileRecord) = PrintingSnapshot(
        catalogueRevision = "catalogue-r0",
        catalogueModels = listOf(profile.model),
        catalogueMediaPresets = emptyList(),
        profiles = listOf(profile),
        bindings = emptyList(),
        jobs = emptyList(),
    )

    private fun profile(templateRevision: Int) = PrinterProfileRecord(
        id = "p1",
        displayName = "Garage printer",
        model = PrinterModel(
            key = "niimbot_b1",
            displayName = "NIIMBOT B1",
            vendor = "NIIMBOT",
            androidSupport = "implemented",
            protocol = PrinterProtocol(family = "niimbot", variant = "d11"),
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
        template = LabelTemplateSpecification(),
        simulationOnly = true,
        resolvedSupportTier = "implemented",
        experimentalPhysicalPrintingEnabled = false,
        canEnableExperimentalPhysicalPrinting = false,
        isDefault = true,
        lastTestStatus = "untested",
        lastTestedAt = null,
        templateKey = "standard",
        templateRevision = templateRevision,
    )
}
