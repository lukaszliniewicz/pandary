package io.github.lukaszliniewicz.pandary.ui

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTextClearance
import androidx.compose.ui.test.performTextInput
import androidx.test.ext.junit.runners.AndroidJUnit4
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntrySource
import io.github.lukaszliniewicz.pandary.domain.DueDate
import io.github.lukaszliniewicz.pandary.domain.DueReason
import io.github.lukaszliniewicz.pandary.domain.RecordState
import io.github.lukaszliniewicz.pandary.domain.Stock
import io.github.lukaszliniewicz.pandary.domain.StockedRecord
import io.github.lukaszliniewicz.pandary.ui.screens.CatalogueScreen
import io.github.lukaszliniewicz.pandary.ui.screens.ShoppingScreen
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryTheme
import java.time.LocalDate
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class StockScreensTest {
    @get:Rule
    val compose = createComposeRule()

    @Test
    fun asksHowManyWereBoughtAndCountsOneUsedAtOnce() {
        val counts = mutableListOf<Pair<String, Int>>()
        compose.setContent {
            PandaryTheme {
                ShoppingScreen(
                    stocked = listOf(
                        StockedRecord(entry("batteries", "AA batteries"), Stock(2, 8)),
                        StockedRecord(entry("filters", "Coffee filters"), Stock(0, 1)),
                        StockedRecord(entry("glasses", "Wine glasses"), Stock(5, toBuy = 1)),
                        StockedRecord(entry("bags", "Bin bags"), Stock(40, 10)),
                    ),
                    blockedNodeIds = setOf("glasses"),
                    ready = true,
                    onOpenRecord = {},
                    onCount = { entry, by -> counts += entry.id to by },
                )
            }
        }

        compose.onNodeWithText("Buy 6").assertIsDisplayed()
        compose.onNodeWithText("2 left, keep at least 8").assertIsDisplayed()
        compose.onNodeWithText("None left, keep at least 1").assertIsDisplayed()
        compose.onNodeWithTag("bought-glasses").assertDoesNotExist()
        saveVisualEvidence("shopping", compose.onRoot())
        compose.onNodeWithTag("used-one-bags").performClick()
        compose.onNodeWithTag("bought-batteries").performClick()
        compose.runOnIdle { assertEquals(listOf("bags" to -1), counts) }
        compose.onNodeWithTag("add-stock-count").performTextClearance()
        compose.onNodeWithTag("add-stock-save").assertIsNotEnabled()
        compose.onNodeWithTag("add-stock-count").performTextInput("12")
        compose.onNodeWithTag("add-stock-save").performClick()
        compose.runOnIdle { assertEquals(listOf("bags" to -1, "batteries" to 12), counts) }
    }

    @Test
    fun saysHowTheListFillsUp() {
        compose.setContent {
            PandaryTheme {
                ShoppingScreen(emptyList(), emptySet(), ready = true, {}, { _, _ -> })
            }
        }
        compose.onNodeWithText("Your list is empty", substring = true).assertIsDisplayed()
    }

    @Test
    fun findLeadsToTheListAndSaysHowManyToBuy() {
        var opened = false
        val drill = entry("drill", "Cordless drill")
        val due = LocalDate.of(2026, 12, 20)
        compose.setContent {
            PandaryTheme {
                CatalogueScreen(
                    workspaceId = "workspace-1",
                    entries = listOf(drill, entry("batteries", "AA batteries")),
                    searchState = CatalogueSearchUiState(),
                    onSearch = { _, _, _, _ -> },
                    onImageSearch = { _, _, _, _ -> },
                    onLoadMore = {},
                    onMessage = {},
                    dueDates = listOf(
                        DueDate(drill, DueReason.Loan, due),
                        DueDate(drill, DueReason.Warranty, due.plusDays(20)),
                    ),
                    today = due.plusDays(3),
                    lentTo = mapOf("drill" to "Anna"),
                    toBuy = mapOf("batteries" to 6),
                    onOpenShopping = { opened = true },
                )
            }
        }

        compose.onNodeWithText("Buy 6").assertIsDisplayed()
        saveVisualEvidence("find-tiles", compose.onRoot())
        compose.onNodeWithTag("catalogue-shopping-summary").performClick()
        compose.runOnIdle { assertTrue(opened) }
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
