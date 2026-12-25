package io.github.lukaszliniewicz.pandary.ui.screens

import io.github.lukaszliniewicz.pandary.data.search.CatalogueSearchMode
import io.github.lukaszliniewicz.pandary.data.search.CatalogueSemanticSource
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntrySource
import io.github.lukaszliniewicz.pandary.domain.CatalogueScope
import io.github.lukaszliniewicz.pandary.domain.RecordState
import io.github.lukaszliniewicz.pandary.ui.CatalogueSearchUiState
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class CatalogueSearchRestoreTest {
    @Test
    fun imageModeRequiresTheLiveMatchingSearchThatStillOwnsItsBytes() {
        val live = CatalogueSearchUiState(
            active = true,
            workspaceId = "workspace-a",
            imageName = "lantern.jpg",
            mode = CatalogueSearchMode.Hybrid,
            semanticSources = CatalogueSemanticSource.entries.toSet(),
            scope = CatalogueScope.Everything,
        )

        assertTrue(hasLiveImageSearch(true, "lantern.jpg", "workspace-a", live))
        assertFalse(hasLiveImageSearch(true, "other.jpg", "workspace-a", live))
        assertFalse(hasLiveImageSearch(true, "lantern.jpg", "workspace-b", live))
        assertFalse(
            hasLiveImageSearch(true, "lantern.jpg", "workspace-a", live.copy(active = false)),
        )
    }

    @Test
    fun matchingLiveTextSearchIsNotReissuedWhenTheListIsRestored() {
        val live = CatalogueSearchUiState(
            active = true,
            workspaceId = "workspace-a",
            query = "lantern",
            mode = CatalogueSearchMode.Hybrid,
            semanticSources = setOf(CatalogueSemanticSource.Description),
            scope = CatalogueScope.Items,
            entries = emptyList(),
            hasMore = true,
            nextOffset = 100,
        )

        assertTrue(
            hasLiveTextSearch(
                workspaceId = "workspace-a",
                query = "lantern",
                mode = CatalogueSearchMode.Hybrid,
                semanticSources = setOf(CatalogueSemanticSource.Description),
                scope = CatalogueScope.Items,
                searchState = live,
            ),
        )
        assertFalse(
            hasLiveTextSearch(
                workspaceId = "workspace-a",
                query = "lantern",
                mode = CatalogueSearchMode.Semantic,
                semanticSources = setOf(CatalogueSemanticSource.Description),
                scope = CatalogueScope.Items,
                searchState = live,
            ),
        )
        assertFalse(
            hasLiveTextSearch(
                workspaceId = "workspace-a",
                query = "lantern",
                mode = CatalogueSearchMode.Hybrid,
                semanticSources = setOf(CatalogueSemanticSource.Description),
                scope = CatalogueScope.Items,
                searchState = live.copy(active = false),
            ),
        )
        assertFalse(
            hasLiveTextSearch(
                workspaceId = "workspace-b",
                query = "lantern",
                mode = CatalogueSearchMode.Hybrid,
                semanticSources = setOf(CatalogueSemanticSource.Description),
                scope = CatalogueScope.Items,
                searchState = live,
            ),
        )
    }

    @Test
    fun displayCopyIsBoundedWithoutChangingSearchState() {
        val original = "x".repeat(10_000)

        val preview = catalogueSearchDisplayText(original, CATALOGUE_SERVER_COPY_MAX_CHARS)

        assertTrue(preview.endsWith("…"))
        assertTrue(preview.length <= CATALOGUE_SERVER_COPY_MAX_CHARS)
        assertTrue(original.length == 10_000)
    }

    @Test
    fun restoredActiveSearchDropsAKnownNodeAfterItMovesToArchived() {
        val stale = entry("fixture", "Ready fixture")

        val results = reconcileRestoredCatalogueResults(
            savedEntries = listOf(stale),
            activeEntries = emptyList(),
            archivedEntries = listOf(stale.copy(state = RecordState.Archived, isArchived = true)),
        )

        assertTrue(results.isEmpty())
    }

    @Test
    fun restoredLiveServerPageKeepsAnUnknownRemoteResult() {
        val remoteOnly = entry("remote-only", "Server result", isCachedCanonical = false)

        val results = reconcileRestoredCatalogueResults(
            savedEntries = listOf(remoteOnly),
            activeEntries = emptyList(),
            archivedEntries = emptyList(),
        )

        assertEquals(listOf(remoteOnly), results)
    }

    @Test
    fun restoredSearchDropsACachedCanonicalNodeThatDisappearsAfterDeletion() {
        val deleted = entry("deleted", "Deleted fixture")

        val results = reconcileRestoredCatalogueResults(
            savedEntries = listOf(deleted),
            activeEntries = emptyList(),
            archivedEntries = emptyList(),
        )

        assertTrue(results.isEmpty())
    }

    @Test
    fun matchingSearchIncludesNewlyFinalizedLocalCapturesWithoutRerankingRemotePages() {
        val rankedFirst = entry("remote-2", "Second server page", isCachedCanonical = false)
        val rankedSecond = entry("remote-1", "First server page", isCachedCanonical = false)
        val freshLocal = entry(
            "new-capture",
            "Unsent photo",
        ).copy(source = CatalogueEntrySource.Local)
        val results = reconcileRestoredCatalogueResults(
            savedEntries = listOf(rankedFirst, rankedSecond),
            activeEntries = listOf(freshLocal),
            archivedEntries = emptyList(),
            matchingLocalEntries = listOf(freshLocal),
        )
        assertEquals(listOf(rankedFirst, rankedSecond, freshLocal), results)
    }

    @Test
    fun freshLocalReconciliationRespectsCurrentFiltersAndDoesNotDuplicateSavedRows() {
        val local = entry("local", "Old note").copy(source = CatalogueEntrySource.Local)
        val amended = local.copy(title = "Updated note")
        val outsideFilter = entry("other", "Other place").copy(source = CatalogueEntrySource.Local)
        val matching = reconcileRestoredCatalogueResults(
            savedEntries = listOf(local),
            activeEntries = listOf(amended, outsideFilter),
            archivedEntries = emptyList(),
            matchingLocalEntries = listOf(amended),
        )
        assertEquals(listOf(amended), matching)
        assertTrue(
            reconcileRestoredCatalogueResults(
                savedEntries = listOf(local),
                activeEntries = listOf(amended),
                archivedEntries = emptyList(),
                matchingLocalEntries = emptyList(),
            ).isEmpty(),
        )
    }

    @Test
    fun localCaptureRemainsVisibleWhenSyncPromotesItToACanonicalRecord() {
        val local = entry("capture", "Unsent photo").copy(source = CatalogueEntrySource.Local)
        val canonical = local.copy(
            source = CatalogueEntrySource.Canonical,
            title = "Classified item",
        )
        assertEquals(
            listOf(canonical),
            reconcileRestoredCatalogueResults(
                savedEntries = listOf(local),
                activeEntries = listOf(canonical),
                archivedEntries = emptyList(),
                matchingLocalEntries = emptyList(),
            ),
        )
    }

    private fun entry(id: String, title: String, isCachedCanonical: Boolean = true) =
        CatalogueEntry(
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
            isCachedCanonical = isCachedCanonical,
        )
}
