package io.github.lukaszliniewicz.pandary.ui.screens

import io.github.lukaszliniewicz.pandary.data.search.CatalogueSearchMode
import io.github.lukaszliniewicz.pandary.data.search.CatalogueSearchOrigin
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntrySource
import io.github.lukaszliniewicz.pandary.domain.CatalogueTitleSource
import io.github.lukaszliniewicz.pandary.domain.LocationKind
import io.github.lukaszliniewicz.pandary.domain.LocationNode
import io.github.lukaszliniewicz.pandary.domain.MarkerStrategy
import io.github.lukaszliniewicz.pandary.domain.RecordState
import io.github.lukaszliniewicz.pandary.ui.CatalogueSearchUiState
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class CatalogueFindHelpersTest {
    @Test
    fun placeholderTitlesReadAsNotNamedYet() {
        assertEquals("Not named yet", entry("a", "Untitled item").cardTitle())
        assertEquals("Not named yet", entry("b", "Unclassified photo").cardTitle())
        assertEquals("Not named yet", entry("c", "unclassified item").cardTitle())
        assertEquals(
            "Not named yet",
            entry("d", "Untitled place")
                .copy(titleSource = CatalogueTitleSource.Placeholder)
                .cardTitle(),
        )
        assertEquals("Field lantern", entry("e", "Field lantern").cardTitle())
        assertEquals(
            "AI suggested lantern",
            entry("f", "AI suggested lantern")
                .copy(titleSource = CatalogueTitleSource.Suggested)
                .cardTitle(),
        )
    }

    @Test
    fun recordCodeSuffixesDoNotBreakPlacePaths() {
        assertEquals("Home › Box usb", cataloguePlacePath("Home › Box usb #3"))
        assertEquals("Home › Box usb", cataloguePlacePath(" Home › Box usb "))
        assertEquals("", cataloguePlacePath(""))
    }

    @Test
    fun aPartIsWhereTheThingItIsFittedInIs() {
        val room = place("room", null, "Pokoj L", "Pokoj L")
        val sensor = entry("sensor", "Sensor").copy(parentId = "room")
        val board = entry("board", "Board").copy(parentId = "sensor", isPart = true)
        assertTrue(board.isInPlace(room, parentsById(listOf(sensor, board), listOf(room))))
    }

    @Test
    fun placeFilterKeepsThePlaceItsChildrenAndNothingAboveIt() {
        val home = place("home", null, "Home", "Home")
        val room = place("room", "home", "Pokoj L", "Home › Pokoj L")
        val box = place("box", "room", "Box usb #3", "Home › Pokoj L › Box usb #3")

        assertTrue(entry("x", "x").copy(locationBreadcrumb = "Home").isInPlace(home))
        assertTrue(
            entry("x", "x")
                .copy(locationBreadcrumb = "Home › Pokoj L › Box usb")
                .isInPlace(box),
        )
        assertTrue(
            entry("x", "x")
                .copy(locationBreadcrumb = "Home › Pokoj L › Box usb")
                .isInPlace(room),
        )
        assertTrue(entry("box", "Box").isInPlace(box))
        assertFalse(
            entry("x", "x")
                .copy(locationBreadcrumb = "Home › Kitchen")
                .isInPlace(room),
        )
        assertFalse(entry("x", "x").copy(locationBreadcrumb = "Home").isInPlace(room))
        assertTrue(entry("x", "x").copy(locationBreadcrumb = "Anything").isInPlace(null))
    }

    @Test
    fun placeFilterWalksAncestryByIdSoSameNamedBoxesStayApart() {
        val boxA = place("a", "room", "Box", "Home › Garage › Box")
        val boxB = place("b", "room", "Box", "Home › Garage › Box")
        val room = place("room", "home", "Garage", "Home › Garage")
        val parents = mapOf("a" to "room", "b" to "room", "room" to "home", "home" to null)
        val inA = entry("x", "x").copy(parentId = "a", locationBreadcrumb = "Home › Garage › Box")

        assertTrue(inA.isInPlace(boxA, parents))
        assertFalse(inA.isInPlace(boxB, parents))
        assertTrue(inA.isInPlace(room, parents))
    }

    @Test
    fun searchModeNamesMapToTheServerModes() {
        assertEquals("Exact words", CatalogueSearchMode.Lexical.label)
        assertEquals("Best match", CatalogueSearchMode.Hybrid.label)
        assertEquals("Similar meaning", CatalogueSearchMode.Semantic.label)
    }

    @Test
    fun fallbackNoteAppearsOnlyForPhoneOnlyResults() {
        assertNull(catalogueFallbackNote(null))
        assertNull(
            catalogueFallbackNote(
                CatalogueSearchUiState(origin = CatalogueSearchOrigin.Server),
            ),
        )
        assertNull(
            catalogueFallbackNote(
                CatalogueSearchUiState(origin = CatalogueSearchOrigin.ServerDegraded),
            ),
        )
        assertEquals(
            "The server is unreachable. Showing this phone's catalogue.",
            catalogueFallbackNote(
                CatalogueSearchUiState(origin = CatalogueSearchOrigin.LocalOffline),
            ),
        )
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
    )

    private fun place(id: String, parentId: String?, name: String, breadcrumb: String) =
        LocationNode(
            id = id,
            parentId = parentId,
            name = name,
            kind = LocationKind.Box,
            markerStrategy = MarkerStrategy.MarkLater,
            shortCode = "",
            createdAt = 0,
            breadcrumb = breadcrumb,
            depth = breadcrumb.count { it == '›' },
            directCaptureCount = 0,
        )
}
