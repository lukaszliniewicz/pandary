package io.github.lukaszliniewicz.pandary.ui.screens

import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntrySource
import io.github.lukaszliniewicz.pandary.domain.CatalogueTitleSource
import io.github.lukaszliniewicz.pandary.domain.LocationKind
import io.github.lukaszliniewicz.pandary.domain.LocationNode
import io.github.lukaszliniewicz.pandary.domain.MarkerStrategy
import io.github.lukaszliniewicz.pandary.domain.RecordState
import org.junit.Assert.assertEquals
import org.junit.Test

class PlaceContentsTest {
    private fun place(id: String, parent: String? = null) = LocationNode(
        id = id,
        parentId = parent,
        name = id,
        kind = LocationKind.Box,
        markerStrategy = MarkerStrategy.MarkLater,
        shortCode = "PND-$id",
        createdAt = 0,
        breadcrumb = id,
        depth = 0,
        directCaptureCount = 0,
    )

    private fun entry(
        id: String,
        parent: String?,
        title: String = id,
        titleSource: CatalogueTitleSource = CatalogueTitleSource.Accepted,
        sortTimestamp: Long = 0,
        archived: Boolean = false,
    ) = CatalogueEntry(
        id = id,
        source = CatalogueEntrySource.Canonical,
        title = title,
        kindKey = "item",
        kindLabel = "Item",
        state = RecordState.Ready,
        locationBreadcrumb = "",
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
        sortTimestamp = sortTimestamp,
        parentId = parent,
        titleSource = titleSource,
        isArchived = archived,
    )

    @Test
    fun contentsSplitIntoNestedPlacesAndDirectItemsNewestFirst() {
        val locations = listOf(place("box"), place("inner", "box"), place("other"))
        val entries = listOf(
            entry("box", null),
            entry("inner", "box"),
            entry("old", "box", sortTimestamp = 1),
            entry("new", "box", sortTimestamp = 2),
            entry("elsewhere", "other"),
            entry("gone", "box", archived = true),
        )
        val contents = placeContents("box", locations, entries)
        assertEquals(listOf("inner"), contents.places.map { it.id })
        assertEquals(listOf("new", "old"), contents.items.map { it.id })
    }

    @Test
    fun placeholderTitlesShowAsNotNamedYet() {
        assertEquals(
            "Not named yet",
            entry("a", null, "Untitled item", CatalogueTitleSource.Placeholder).displayTitle(),
        )
        assertEquals("Not named yet", entry("a", null, "Unclassified photo").displayTitle())
        assertEquals("Not named yet", entry("a", null, "  ").displayTitle())
        assertEquals("Hammer", entry("a", null, " Hammer ").displayTitle())
    }
}
