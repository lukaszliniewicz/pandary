package io.github.lukaszliniewicz.pandary.ui.screens

import io.github.lukaszliniewicz.pandary.domain.LocationKind
import io.github.lukaszliniewicz.pandary.domain.LocationNode
import io.github.lukaszliniewicz.pandary.domain.MarkerStrategy
import org.junit.Assert.assertEquals
import org.junit.Test

class PlacesPresentationTest {
    private fun place(
        id: String,
        parent: String? = null,
        depth: Int = 0,
        count: Int = 0,
        kind: LocationKind = LocationKind.Box,
    ) = LocationNode(
        id = id,
        parentId = parent,
        name = id,
        kind = kind,
        markerStrategy = MarkerStrategy.MarkLater,
        shortCode = "PND-$id",
        createdAt = 0,
        breadcrumb = id,
        depth = depth,
        directCaptureCount = count,
    )

    private val tree = listOf(
        place("house"),
        place("room", "house", 1),
        place("shelf", "room", 2),
        place("garage"),
    )

    @Test
    fun collapsedPlacesHideTheirDescendants() {
        val rows = visiblePlaceRows(tree, emptySet())
        assertEquals(listOf("house", "garage"), rows.map { it.location.id })
        assertEquals(listOf(true, false), rows.map { it.hasChildren })
    }

    @Test
    fun expandingRevealsOnlyTheNextLevelUntilItsChildrenOpen() {
        assertEquals(
            listOf("house", "room", "garage"),
            visiblePlaceRows(tree, setOf("house")).map { it.location.id },
        )
        assertEquals(
            listOf("house", "room", "shelf", "garage"),
            visiblePlaceRows(tree, setOf("house", "room")).map { it.location.id },
        )
        // An expanded child under a collapsed parent stays hidden.
        assertEquals(
            listOf("house", "garage"),
            visiblePlaceRows(tree, setOf("room")).map { it.location.id },
        )
    }

    @Test
    fun aPlaceWithAnUnknownParentShowsAtTheTop() {
        val rows = visiblePlaceRows(listOf(place("orphan", "missing", 1)), emptySet())
        assertEquals(listOf("orphan"), rows.map { it.location.id })
    }

    @Test
    fun ancestorsOfTheCurrentPlaceAreListedNearestFirst() {
        assertEquals(listOf("room", "house"), placeAncestorIds("shelf", tree).toList())
        assertEquals(emptySet<String>(), placeAncestorIds("house", tree))
        assertEquals(emptySet<String>(), placeAncestorIds(null, tree))
    }

    @Test
    fun rowDetailReadsKindAndItemCount() {
        assertEquals("Box · 26 items", placeRowDetail(place("a", count = 26)))
        assertEquals("Box · 1 item", placeRowDetail(place("a", count = 1)))
        assertEquals("Shelf · No items", placeRowDetail(place("a", kind = LocationKind.Shelf)))
    }
}
