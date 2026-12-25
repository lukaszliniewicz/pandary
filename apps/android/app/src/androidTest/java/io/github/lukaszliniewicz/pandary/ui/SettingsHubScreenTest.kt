package io.github.lukaszliniewicz.pandary.ui

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import io.github.lukaszliniewicz.pandary.BuildConfig
import io.github.lukaszliniewicz.pandary.printing.PrintingSnapshot
import io.github.lukaszliniewicz.pandary.sync.PrinterServerState
import io.github.lukaszliniewicz.pandary.ui.screens.SettingsHubScreen
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryTheme
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test

class SettingsHubScreenTest {
    @get:Rule
    val compose = createComposeRule()

    @Test
    fun setupHubShowsPeerRoutesAndOpensOnlyTheSelectedRoute() {
        var openedServerAndAccount = 0
        var openedPrintersAndLabels = 0
        var openedProperties = 0
        compose.setContent {
            PandaryTheme {
                SettingsHubScreen(
                    serverState = PrinterServerState(role = "owner"),
                    printingSnapshot = emptyPrintingSnapshot(),
                    onOpenServerAndAccount = { openedServerAndAccount += 1 },
                    onOpenPrintersAndLabels = { openedPrintersAndLabels += 1 },
                    onOpenProperties = { openedProperties += 1 },
                )
            }
        }

        compose.onNodeWithText("Server & account").assertIsDisplayed()
        compose.onNodeWithText("Printers & labels").assertIsDisplayed()
        compose.onNodeWithText("Properties").assertIsDisplayed()
        compose.onNodeWithText("No printer set up").assertIsDisplayed()
        compose.onNodeWithText("About").assertIsDisplayed()
        compose.onNodeWithText(
            "Pandary ${BuildConfig.VERSION_NAME} (build ${BuildConfig.VERSION_CODE})",
        ).assertIsDisplayed()

        compose.onNodeWithTag("setup-server-account-route").performClick()
        compose.runOnIdle {
            assertEquals(1, openedServerAndAccount)
            assertEquals(0, openedPrintersAndLabels)
        }

        compose.onNodeWithTag("setup-printers-labels-route").performClick()
        compose.runOnIdle {
            assertEquals(1, openedServerAndAccount)
            assertEquals(1, openedPrintersAndLabels)
        }

        compose.onNodeWithTag("setup-properties-route").performClick()
        compose.runOnIdle {
            assertEquals(1, openedProperties)
        }
    }

    @Test
    fun propertiesAreHiddenFromPeopleWithoutAnAdministratorRole() {
        compose.setContent {
            PandaryTheme {
                SettingsHubScreen(
                    serverState = PrinterServerState(role = "member"),
                    printingSnapshot = emptyPrintingSnapshot(),
                    onOpenServerAndAccount = {},
                    onOpenPrintersAndLabels = {},
                    onOpenProperties = {},
                )
            }
        }

        compose.onNodeWithText("Properties").assertDoesNotExist()
        compose.onNodeWithTag("setup-properties-route").assertDoesNotExist()
    }

    private fun emptyPrintingSnapshot() = PrintingSnapshot(
        catalogueRevision = "catalogue-r0",
        catalogueModels = emptyList(),
        catalogueMediaPresets = emptyList(),
        profiles = emptyList(),
        bindings = emptyList(),
        jobs = emptyList(),
    )
}
