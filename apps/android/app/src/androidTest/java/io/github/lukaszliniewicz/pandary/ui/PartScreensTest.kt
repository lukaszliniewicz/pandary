package io.github.lukaszliniewicz.pandary.ui

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.hasTestTag
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollToNode
import androidx.compose.ui.test.performTextInput
import androidx.test.ext.junit.runners.AndroidJUnit4
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntrySource
import io.github.lukaszliniewicz.pandary.domain.LeftAs
import io.github.lukaszliniewicz.pandary.domain.RecordState
import io.github.lukaszliniewicz.pandary.ui.screens.CatalogueDetailScreen
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryTheme
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class PartScreensTest {
    @get:Rule
    val compose = createComposeRule()

    private val box = entry("box", "Electronics 1", "Garage", null)
        .copy(isStructural = true, isContainer = true)
    private val sensor = entry("sensor", "Temperature sensor", "Living room", "room")
    private val board = entry("board", "ESP32 development board", IN_SENSOR, "sensor")
        .copy(isPart = true, keptBeforeId = "box")
    private val humidity = entry(
        "dht",
        "DHT22 temperature and humidity sensor",
        IN_SENSOR,
        "sensor",
    )
        .copy(isPart = true, keptBeforeId = "box")
    private val lot = entry("lot", "BMP280 pressure sensor", "Garage › Electronics 1", "box")
        .copy(quantity = 8, quantityIsCanonical = true)
    private val all = listOf(box, sensor, board, humidity, lot)

    private val opened = mutableListOf<String>()
    private val moves = mutableListOf<String?>()
    private val fitted = mutableListOf<Pair<String, String>>()
    private val archived = mutableListOf<LeftAs?>()

    private fun show(entry: CatalogueEntry, entries: List<CatalogueEntry> = all) {
        compose.setContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = entry,
                    cachedOnDevice = true,
                    moveDestinationEntries = entries,
                    onMoveCanonical = { moves += it },
                    onFit = { part, wholeId -> fitted += part.id to wholeId },
                    onOpenRecord = { opened += it },
                    onSetCanonicalArchived = { _, reason -> archived += reason },
                )
            }
        }
    }

    private fun more(action: String) {
        compose.onNodeWithTag("catalogue-detail-list")
            .performScrollToNode(hasTestTag("catalogue-record-actions"))
        compose.onNodeWithTag("catalogue-record-actions").performClick()
        compose.onNodeWithTag(action).performClick()
    }

    @Test
    fun aThingListsItsPartsAndTakesOneMore() {
        show(sensor)
        compose.onNodeWithTag("catalogue-detail-list")
            .performScrollToNode(hasTestTag("catalogue-parts"))
        saveVisualEvidence("parts-of-a-thing", compose.onRoot())
        compose.onNodeWithTag("catalogue-part-dht").performClick()
        compose.runOnIdle { assertEquals(listOf("dht"), opened) }

        compose.onNodeWithTag("catalogue-add-part").performClick()
        compose.onNodeWithTag("pick-record-confirm").assertIsNotEnabled()
        // What is in it already, and the thing itself, are not offered.
        compose.onNodeWithTag("pick-record-board").assertDoesNotExist()
        compose.onNodeWithTag("pick-record-sensor").assertDoesNotExist()
        compose.onNodeWithTag("pick-record-query").performTextInput("bmp")
        compose.onNodeWithTag("pick-record-lot").performClick()
        compose.onNodeWithText("You have 8", substring = true).assertIsDisplayed()
        saveVisualEvidence("add-a-part", compose.onNodeWithTag("pick-record-dialog"))
        compose.onNodeWithTag("pick-record-confirm").performClick()
        compose.runOnIdle { assertEquals(listOf("lot" to "sensor"), fitted) }
    }

    @Test
    fun aPartSaysWhatItIsInAndGoesBackWhereItWas() {
        show(board)
        compose.onNodeWithText("Part of Temperature sensor").assertIsDisplayed()
        saveVisualEvidence("part-of-a-thing", compose.onRoot())
        compose.onNodeWithText("Part of Temperature sensor").performClick()
        compose.onNodeWithTag("catalogue-take-out").performClick()
        compose.runOnIdle {
            assertEquals(listOf("sensor"), opened)
            assertEquals(listOf<String?>("box"), moves)
        }
    }

    @Test
    fun aPartWithoutAnOldPlaceAsksWhereItGoes() {
        show(board.copy(keptBeforeId = null))
        compose.onNodeWithTag("catalogue-take-out").performClick()
        compose.onNodeWithTag("catalogue-move-dialog").assertIsDisplayed()
        compose.runOnIdle { assertEquals(emptyList<String?>(), moves) }
    }

    @Test
    fun aThingIsFittedIntoAnother() {
        show(lot)
        more("catalogue-fit-action")
        compose.onNodeWithText("Fit one of", substring = true).assertIsDisplayed()
        compose.onNodeWithTag("pick-record-box").assertDoesNotExist()
        compose.onNodeWithTag("pick-record-sensor").performClick()
        compose.onNodeWithTag("pick-record-confirm").performClick()
        compose.runOnIdle { assertEquals(listOf("lot" to "sensor"), fitted) }
    }

    @Test
    fun archivingAsksWhatHappenedAndSaysThatPartsGoToo() {
        show(sensor)
        more("catalogue-lifecycle-action")
        compose.onNodeWithText("Its 2 parts go with it.", substring = true).assertIsDisplayed()
        compose.onNodeWithTag("catalogue-archive-given_away").performClick()
        saveVisualEvidence(
            "archive-reason",
            compose.onNodeWithTag("catalogue-archive-confirmation"),
        )
        compose.onNodeWithTag("catalogue-archive-confirm").performClick()
        compose.runOnIdle { assertEquals(listOf<LeftAs?>(LeftAs.GivenAway), archived) }
    }

    private fun entry(id: String, title: String, place: String, parentId: String?) = CatalogueEntry(
        id = id,
        source = CatalogueEntrySource.Canonical,
        title = title,
        kindKey = "item",
        kindLabel = "Item",
        state = RecordState.Ready,
        locationBreadcrumb = place,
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
        version = 3,
        isCachedCanonical = true,
        hasValidCachedDetail = true,
        parentId = parentId,
    )

    private companion object {
        const val IN_SENSOR = "Living room › Temperature sensor"
    }
}
