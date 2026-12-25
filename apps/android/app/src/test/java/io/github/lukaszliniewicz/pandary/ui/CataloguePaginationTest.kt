package io.github.lukaszliniewicz.pandary.ui

import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntrySource
import io.github.lukaszliniewicz.pandary.domain.RecordState
import org.junit.Assert.assertEquals
import org.junit.Test

class CataloguePaginationTest {
    @Test
    fun laterServerPagesRemainAheadOfPendingLocalMatchesAndDeduplicateIds() {
        val first = entry("server-1", CatalogueEntrySource.Canonical)
        val pending = entry("pending", CatalogueEntrySource.Local)
        val repeatedFirst = first.copy(title = "Repeated")
        val second = entry("server-2", CatalogueEntrySource.Canonical)

        val merged = mergeCataloguePages(
            existing = listOf(first, pending),
            next = listOf(repeatedFirst, second, pending),
        )

        assertEquals(listOf("server-1", "server-2", "pending"), merged.map(CatalogueEntry::id))
        assertEquals("Entry server-1", merged.first().title)
    }

    private fun entry(id: String, source: CatalogueEntrySource) = CatalogueEntry(
        id = id,
        source = source,
        title = "Entry $id",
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
    )
}
