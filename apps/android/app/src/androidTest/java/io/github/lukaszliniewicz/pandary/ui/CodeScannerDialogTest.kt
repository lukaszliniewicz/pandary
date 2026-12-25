package io.github.lukaszliniewicz.pandary.ui

import android.Manifest
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.test.platform.app.InstrumentationRegistry
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntrySource
import io.github.lukaszliniewicz.pandary.domain.LabelScanResult
import io.github.lukaszliniewicz.pandary.domain.RecordState
import io.github.lukaszliniewicz.pandary.ui.screens.CatalogueScreen
import io.github.lukaszliniewicz.pandary.ui.screens.MoveCanonicalItemDialog
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryTheme
import org.junit.Before
import org.junit.Rule
import org.junit.Test

class CodeScannerDialogTest {
    @get:Rule
    val compose = createComposeRule()

    private val noLabels: (String, (LabelScanResult) -> Unit) -> Unit = { _, answer ->
        answer(LabelScanResult.NotPandary("No label"))
    }

    @Before
    fun allowTheCamera() {
        keepAuditActivityAwake()
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        instrumentation.uiAutomation.grantRuntimePermission(
            instrumentation.targetContext.packageName,
            Manifest.permission.CAMERA,
        )
    }

    @Test
    fun findOpensTheScannerAndClosesItAgain() {
        compose.setContent {
            PandaryTheme {
                CatalogueScreen(
                    workspaceId = "workspace-a",
                    entries = listOf(entry("lamp", "Lamp")),
                    searchState = CatalogueSearchUiState(),
                    onSearch = { _, _, _, _ -> },
                    onImageSearch = { _, _, _, _ -> },
                    onLoadMore = {},
                    onMessage = {},
                    onResolveLabel = noLabels,
                )
            }
        }

        compose.onNodeWithTag("catalogue-scan").performClick()
        compose.onNodeWithText("Scan a label or book").assertIsDisplayed()
        compose.onNodeWithTag("code-scanner-status").assertIsDisplayed()
        compose.onNodeWithContentDescription("Close the scanner").performClick()
        compose.onNodeWithTag("code-scanner").assertDoesNotExist()
        compose.onNodeWithText("Lamp").assertIsDisplayed()
    }

    @Test
    fun moveOffersTheScannerOnlyWhenLabelsCanBeLookedUp() {
        compose.setContent {
            PandaryTheme {
                MoveCanonicalItemDialog(
                    entry = entry("lamp", "Lamp"),
                    cachedEntries = listOf(entry("box", "Blue box").copy(isContainer = true)),
                    onDismiss = {},
                    onMove = {},
                    onResolveLabel = noLabels,
                )
            }
        }

        compose.onNodeWithTag("catalogue-move-scan").performClick()
        compose.onNodeWithText("Point the camera at the label on the box or shelf.")
            .assertIsDisplayed()
        compose.onNodeWithContentDescription("Close the scanner").performClick()
        compose.onNodeWithText("Blue box").assertIsDisplayed()
    }

    private fun entry(id: String, title: String) = CatalogueEntry(
        id = id,
        source = CatalogueEntrySource.Canonical,
        title = title,
        kindKey = "item",
        kindLabel = "Item",
        state = RecordState.Ready,
        locationBreadcrumb = "Garage",
        description = null,
        localNote = null,
        quantity = null,
        localPhotoPath = null,
        representativeMediaId = null,
        representativeMediaUrl = null,
        audioPath = null,
        labels = emptyList(),
        tags = emptyList(),
        facts = emptyList(),
        searchTerms = emptyList(),
        sortTimestamp = 0,
        isCachedCanonical = true,
    )
}
