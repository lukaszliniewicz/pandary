package io.github.lukaszliniewicz.pandary.ui

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.performClick
import androidx.test.ext.junit.runners.AndroidJUnit4
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntrySource
import io.github.lukaszliniewicz.pandary.domain.DueDate
import io.github.lukaszliniewicz.pandary.domain.DueReason
import io.github.lukaszliniewicz.pandary.domain.LentRecord
import io.github.lukaszliniewicz.pandary.domain.Loan
import io.github.lukaszliniewicz.pandary.domain.RecordState
import io.github.lukaszliniewicz.pandary.ui.screens.DueScreen
import io.github.lukaszliniewicz.pandary.ui.screens.LentOutScreen
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryTheme
import java.time.LocalDate
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class LoanScreensTest {
    @get:Rule
    val compose = createComposeRule()

    private val today = LocalDate.of(2026, 12, 23)
    private val drill = Loan("Anna", LocalDate.of(2026, 11, 5), LocalDate.of(2026, 12, 20))

    @Test
    fun groupsWhatIsLentByPersonAndAsksBeforeTakingItBack() {
        val returned = mutableListOf<String>()
        compose.setContent {
            PandaryTheme {
                LentOutScreen(
                    lent = listOf(
                        lent("drill", "Cordless drill", drill),
                        lent("novel", "The Issa Valley", Loan("anna")),
                        lent("tent", "Tent", Loan("Tom", LocalDate.of(2026, 12, 2))),
                    ),
                    today = today,
                    pendingNodeIds = setOf("tent"),
                    ready = true,
                    onOpenRecord = {},
                    onReturned = { returned += it.id },
                )
            }
        }

        compose.onNodeWithText("Anna").assertIsDisplayed()
        compose.onNodeWithText("anna").assertDoesNotExist()
        compose.onNodeWithText("Since when is not known").assertIsDisplayed()
        compose.onNodeWithTag("returned-tent").assertDoesNotExist()
        saveVisualEvidence("lent-out", compose.onRoot())
        compose.onNodeWithTag("returned-drill").performClick()
        compose.runOnIdle { assertTrue(returned.isEmpty()) }
        compose.onNodeWithTag("return-confirm").performClick()
        compose.runOnIdle { assertEquals(listOf("drill"), returned) }
    }

    @Test
    fun aLoanThatIsOverdueNamesTheBorrowerAndCanBeTakenBack() {
        val returned = mutableListOf<String>()
        compose.setContent {
            PandaryTheme {
                DueScreen(
                    dates = listOf(
                        DueDate(
                            entry("drill", "Cordless drill"),
                            DueReason.Loan,
                            requireNotNull(drill.dueBack),
                            drill,
                        ),
                    ),
                    today = today,
                    pendingNodeIds = emptySet(),
                    ready = true,
                    onOpenRecord = {},
                    onServiced = null,
                    onReturned = { returned += it.id },
                )
            }
        }

        compose.onNodeWithText("Lent to Anna · Garage").assertIsDisplayed()
        saveVisualEvidence("due-loan", compose.onRoot())
        compose.onNodeWithTag("returned-drill").performClick()
        compose.runOnIdle { assertTrue(returned.isEmpty()) }
        compose.onNodeWithTag("return-confirm").performClick()
        compose.runOnIdle { assertEquals(listOf("drill"), returned) }
    }

    private fun lent(id: String, title: String, loan: Loan) =
        LentRecord(entry(id, title), requireNotNull(loan.lentTo), loan)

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
