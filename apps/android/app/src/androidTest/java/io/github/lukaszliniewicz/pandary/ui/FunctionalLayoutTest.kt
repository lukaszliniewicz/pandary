package io.github.lukaszliniewicz.pandary.ui

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextReplacement
import androidx.compose.ui.unit.Density
import io.github.lukaszliniewicz.pandary.domain.AttributeDefinition
import io.github.lukaszliniewicz.pandary.domain.CaptureMode
import io.github.lukaszliniewicz.pandary.domain.CaptureProcessingTiming
import io.github.lukaszliniewicz.pandary.domain.CatalogueAttributeValue
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntrySource
import io.github.lukaszliniewicz.pandary.domain.LocationKind
import io.github.lukaszliniewicz.pandary.domain.LocationNode
import io.github.lukaszliniewicz.pandary.domain.MarkerStrategy
import io.github.lukaszliniewicz.pandary.domain.OutboxOperation
import io.github.lukaszliniewicz.pandary.domain.OutboxRecord
import io.github.lukaszliniewicz.pandary.domain.RecordState
import io.github.lukaszliniewicz.pandary.domain.SyncState
import io.github.lukaszliniewicz.pandary.ui.screens.AttributePropertiesCard
import io.github.lukaszliniewicz.pandary.ui.screens.CaptureHomeContent
import io.github.lukaszliniewicz.pandary.ui.screens.CatalogueScreen
import io.github.lukaszliniewicz.pandary.ui.screens.PlacesScreen
import io.github.lukaszliniewicz.pandary.ui.screens.QueueScreen
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryTheme
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test

class FunctionalLayoutTest {
    @Before
    fun keepWindowAwake() = keepAuditActivityAwake()

    @get:Rule val compose = createComposeRule()

    @Test
    fun findShowsSearchAndMultipleRecordsWithoutAnIntroductoryScroll() {
        compose.setContent {
            PandaryTheme {
                CatalogueScreen(
                    workspaceId = null,
                    entries = listOf(entry("lantern", "Field lantern"), entry("tools", "Toolbox")),
                    searchState = CatalogueSearchUiState(),
                    onSearch = { _, _, _, _ -> },
                    onImageSearch = { _, _, _, _ -> },
                    onLoadMore = {},
                    onMessage = {},
                )
            }
        }
        compose.onNodeWithTag("catalogue-search-field").assertIsDisplayed()
        compose.onNodeWithText("Field lantern").assertIsDisplayed()
        compose.onNodeWithText("Toolbox").assertIsDisplayed()
        compose.onNodeWithText("Find").assertDoesNotExist()
        saveVisualEvidence("functional-find", compose.onRoot())
    }

    @Test
    fun findOffersReviewBesideTheCountOnlyWhenSomethingWaits() {
        var waiting by mutableStateOf<String?>(null)
        var opened = 0
        compose.setContent {
            PandaryTheme {
                CatalogueScreen(
                    workspaceId = null,
                    entries = listOf(entry("lantern", "Field lantern")),
                    searchState = CatalogueSearchUiState(),
                    onSearch = { _, _, _, _ -> },
                    onImageSearch = { _, _, _, _ -> },
                    onLoadMore = {},
                    onMessage = {},
                    reviewLabel = waiting,
                    onOpenReview = { opened += 1 },
                )
            }
        }
        compose.onNodeWithTag("catalogue-open-review").assertDoesNotExist()
        compose.runOnIdle { waiting = "Review 5+" }
        compose.onNodeWithText("Review 5+").assertIsDisplayed().performClick()
        compose.runOnIdle { assertEquals(1, opened) }
    }

    @Test
    fun captureControlsRemainVisibleAndUsableWithLargeText() {
        var starts = 0
        var asUsual = 0
        var timing by mutableStateOf(CaptureProcessingTiming.Later)
        compose.setContent {
            val density = LocalDensity.current
            CompositionLocalProvider(LocalDensity provides Density(density.density, 1.6f)) {
                PandaryTheme {
                    CaptureHomeContent(
                        currentLocation = null,
                        lastCapture = null,
                        queueCount = 0,
                        mode = CaptureMode.Snap,
                        processingTiming = timing,
                        processingEnabled = true,
                        onOpenQueue = {},
                        onChooseLocation = {},
                        onStart = { starts += 1 },
                        onIdentifyAsUsual = { asUsual += 1 },
                    )
                }
            }
        }
        compose.onNodeWithTag("start-camera-capture").assertIsDisplayed().performClick()
        // A paused default shows one line on home, with a way back to Identify now.
        compose.onNodeWithTag("identify-paused").assertIsDisplayed()
        compose.onNodeWithText("Identify now").performClick()
        compose.runOnIdle {
            assertEquals(1, starts)
            assertEquals(1, asUsual)
            timing = CaptureProcessingTiming.Request
        }
        // A request is for one item, so the way back is to the usual setting.
        compose.onNodeWithText("The next item is a request").assertIsDisplayed()
        compose.onNodeWithText("Not a request").performClick()
        compose.runOnIdle { assertEquals(2, asUsual) }
        saveVisualEvidence("functional-capture-large-text", compose.onRoot())
    }

    @Test
    fun onlyPropertiesWithValuesShowUntilAllPropertiesAreOpened() {
        var edited: String? = null
        compose.setContent {
            PandaryTheme {
                Column(Modifier.verticalScroll(rememberScrollState())) {
                    AttributePropertiesCard(
                        definitions = listOf(
                            property("colour"),
                            property("quantity"),
                            property("purchase_price"),
                            property("resale_value"),
                        ),
                        values = listOf(
                            CatalogueAttributeValue("colour", "Colour", JsonPrimitive("Blue")),
                        ),
                        pendingMutation = null,
                        canEdit = true,
                        onEdit = { edited = it.stableKey },
                    )
                }
            }
        }
        compose.onNodeWithTag("catalogue-property-edit-colour").assertIsDisplayed()
        compose.onNodeWithTag("catalogue-property-edit-purchase_price").assertDoesNotExist()
        compose.onNodeWithTag("catalogue-property-edit-quantity").assertDoesNotExist()
        saveVisualEvidence("functional-values", compose.onRoot())
        compose.onNodeWithText("All properties (4)").performClick()
        compose.onNodeWithTag("catalogue-property-edit-purchase_price").assertIsDisplayed()
        compose.onNodeWithTag(
            "catalogue-property-edit-resale_value",
        ).assertIsDisplayed().performClick()
        compose.runOnIdle { assertEquals("resale_value", edited) }
        compose.onNodeWithTag("catalogue-property-edit-quantity").assertIsDisplayed().performClick()
        compose.runOnIdle { assertEquals("quantity", edited) }
    }

    @Test
    fun addPlaceKeepsBothSelectedParentAndTopLevelAvailable() {
        val location = LocationNode(
            id = "garage",
            parentId = null,
            name = "Garage",
            kind = LocationKind.Room,
            markerStrategy = MarkerStrategy.MarkLater,
            shortCode = "GR",
            createdAt = 0,
            breadcrumb = "Garage",
            depth = 0,
            directCaptureCount = 0,
        )
        var parentId: String? = "unsubmitted"
        compose.setContent {
            PandaryTheme {
                PlacesScreen(
                    locations = listOf(location),
                    currentLocation = location,
                    onOpenPlace = {},
                    onCreateLocation = { request, _, _ -> parentId = request.parentId },
                )
            }
        }
        compose.onNodeWithTag("add-place").assertIsDisplayed().performClick()
        compose.onNodeWithText("Inside Garage").assertIsDisplayed()
        compose.onNodeWithTag("create-place-parent-toggle").performClick()
        compose.onNodeWithText("Use selected place").assertIsDisplayed()
        compose.onNodeWithTag("create-place-parent-toggle").performClick()
        compose.onNodeWithText("Inside Garage").assertIsDisplayed()
        compose.runOnIdle { assertEquals("unsubmitted", parentId) }
        saveVisualEvidence("functional-place-parent", compose.onNodeWithTag("create-place-dialog"))
        compose.onNodeWithTag("create-place-parent-toggle").performClick()
        compose.onNodeWithTag("create-place-name").performTextReplacement("Workbench")
        compose.onNodeWithTag("create-place-submit").performClick()
        compose.runOnIdle { assertEquals(null, parentId) }
    }

    @Test
    fun failedActionsComeBeforeWaitingWorkAndHistoryIsStillAccessible() {
        var retryId: String? = null
        compose.setContent {
            PandaryTheme {
                QueueScreen(
                    entries = listOf(
                        operation("done", "Completed edit", SyncState.Synced),
                        operation("pending", "Waiting upload", SyncState.Pending),
                        operation("failed", "Failed edit", SyncState.Failed),
                    ),
                    recentActivity = emptyList(),
                    onRetry = { retryId = it },
                    onResolveConflict = { _, _ -> },
                )
            }
        }
        compose.onNodeWithText("Completed edit").assertDoesNotExist()
        val failureY = compose.onNodeWithText("Failed edit").fetchSemanticsNode().positionInRoot.y
        val waitingY = compose.onNodeWithText(
            "Waiting upload",
        ).fetchSemanticsNode().positionInRoot.y
        assertTrue(failureY < waitingY)
        compose.onNodeWithText("Try again").performClick()
        compose.runOnIdle { assertEquals("failed", retryId) }
        saveVisualEvidence("functional-queue", compose.onRoot())
        compose.onNodeWithTag("queue-history-toggle").performScrollTo().performClick()
        compose.onNodeWithText("Completed edit").performScrollTo().assertIsDisplayed()
    }

    private fun property(key: String) = AttributeDefinition(
        id = key, stableKey = key, revision = 1,
        displayName = when (key) {
            "purchase_price" -> "Purchase price"
            "resale_value" -> "Resale value"
            "quantity" -> "Quantity"
            else -> "Colour"
        },
        valueType = if (key in setOf("colour", "quantity")) "text" else "json",
        valueSchema = Json.parseToJsonElement(
            """{"type":"object","required":["amount","currency","basis"],
              "properties":{"amount":{"type":"string"},"currency":{"type":"string"},
              "basis":{"type":"string"}}}""",
        ) as JsonObject,
        facetable = false, searchable = true, displayPriority = 1, searchWeight = 1.0,
        applicableKindKeys = listOf("item"), isSystem = true,
        retiredAt = null, mutationPinSupported = true,
    )

    private fun entry(id: String, title: String) = CatalogueEntry(
        id = id, source = CatalogueEntrySource.Canonical, title = title,
        kindKey = "item", kindLabel = "Item", state = RecordState.Ready,
        locationBreadcrumb = "Garage",
        description = "A useful thing from the garage.", localNote = null, quantity = null,
        localPhotoPath = null, representativeMediaId = null, representativeMediaUrl = null,
        audioPath = null, labels = emptyList(), tags = emptyList(), facts = emptyList(),
        searchTerms = listOf(title), sortTimestamp = 0, isCachedCanonical = true,
    )

    private fun operation(id: String, title: String, state: SyncState) = OutboxRecord(
        id = id, aggregateId = id, operation = OutboxOperation.UploadMedia,
        title = title, detail = "Saved on this phone", createdAt = 1, state = state,
        attemptCount = 0, errorCode = null, lastError = null, availableAt = 1,
    )
}
