package io.github.lukaszliniewicz.pandary.ui

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntrySource
import io.github.lukaszliniewicz.pandary.domain.CatalogueEvidenceImage
import io.github.lukaszliniewicz.pandary.domain.RecordState
import io.github.lukaszliniewicz.pandary.domain.ReviewDecompositionItem
import io.github.lukaszliniewicz.pandary.domain.ReviewDecompositionProposal
import io.github.lukaszliniewicz.pandary.sync.RemoteManagedNodeKind
import io.github.lukaszliniewicz.pandary.sync.ReviewUiState
import io.github.lukaszliniewicz.pandary.ui.screens.ReviewScreen
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryTheme
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test

class ReviewScreenTest {
    @get:Rule
    val compose = createComposeRule()

    @Test
    fun groupsSuggestionsByRecordAndCountsRecordsRatherThanRows() {
        val first = proposal(id(1))
        val second = proposal(id(2))
        var opened: String? = null
        compose.setContent {
            PandaryTheme {
                ReviewScreen(
                    state = state(listOf(first, second)),
                    cachedEntries = listOf(source()),
                    pendingNodeMutationIds = emptySet(),
                    onRefresh = {},
                    onReviewSplit = { proposal -> opened = proposal.id },
                )
            }
        }

        compose.onNodeWithText("1 record · 2 split suggestions").assertIsDisplayed()
        compose.onNodeWithTag("review-source-${id(10)}").assertIsDisplayed()
        compose.onNodeWithTag("review-split-${first.id}").performClick()
        compose.runOnIdle { assertEquals(first.id, opened) }
    }

    @Test
    fun openMutationFailsClosedBeforeEditing() {
        val proposal = proposal(id(1))
        compose.setContent {
            PandaryTheme {
                ReviewScreen(
                    state = state(listOf(proposal)),
                    cachedEntries = listOf(source()),
                    pendingNodeMutationIds = setOf(id(10)),
                    onRefresh = {},
                    onReviewSplit = {},
                )
            }
        }

        compose.onNodeWithText("Saved to Queue").assertIsDisplayed()
        compose.onNodeWithTag("review-split-${proposal.id}").assertDoesNotExist()
    }

    @Test
    fun missingAssignedEvidenceRequiresWebReview() {
        val proposal = proposal(id(1)).copy(
            items = proposal(id(1)).items.mapIndexed { index, item ->
                if (index == 0) item.copy(mediaAssetIds = listOf(id(99))) else item
            },
        )
        compose.setContent {
            PandaryTheme {
                ReviewScreen(
                    state = state(listOf(proposal)),
                    cachedEntries = listOf(source()),
                    pendingNodeMutationIds = emptySet(),
                    onRefresh = {},
                    onReviewSplit = {},
                )
            }
        }

        compose.onNodeWithText(
            "Android cannot safely show every image assigned to this suggestion. Review this " +
                "split on the web.",
        )
            .assertIsDisplayed()
        compose.onNodeWithTag("review-split-${proposal.id}").assertDoesNotExist()
    }

    private fun state(proposals: List<ReviewDecompositionProposal>) = ReviewUiState(
        workspaceId = "workspace-a",
        loaded = true,
        proposals = proposals,
        nodeKinds = listOf(
            RemoteManagedNodeKind(id(50), "item", "Item", version = 1),
        ),
    )

    private fun proposal(proposalId: String) = ReviewDecompositionProposal(
        id = proposalId,
        nodeId = id(10),
        nodeTitle = "Desk capture",
        nodeKindKey = "item",
        representativeMediaId = null,
        sourceKind = "model",
        confidence = 0.8,
        evidenceNote = "split these",
        evidenceMediaIds = listOf(id(30)),
        createdAt = "2026-08-14T10:00:00Z",
        items = listOf(
            ReviewDecompositionItem(0, "Book", "", 1, "item", listOf(id(30)), false),
            ReviewDecompositionItem(1, "Cable", "", null, null, emptyList(), false),
        ),
    )

    private fun source() = CatalogueEntry(
        id = id(10),
        source = CatalogueEntrySource.Canonical,
        title = "Desk capture",
        kindKey = "item",
        kindLabel = "Item",
        state = RecordState.Ready,
        locationBreadcrumb = "Home",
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
        version = 7,
        isCachedCanonical = true,
        hasValidCachedDetail = true,
        evidenceImages = listOf(
            CatalogueEvidenceImage(id(30), id(40), "image/jpeg", "photo", 0, null),
        ),
    )

    private fun id(value: Int): String =
        "00000000-0000-0000-0000-${value.toString().padStart(12, '0')}"
}
