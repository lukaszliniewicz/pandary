package io.github.lukaszliniewicz.pandary.ui.screens

import io.github.lukaszliniewicz.pandary.domain.LocationKind
import io.github.lukaszliniewicz.pandary.domain.LocationNode
import io.github.lukaszliniewicz.pandary.domain.MarkerStrategy
import org.junit.Assert.assertEquals
import org.junit.Test

class MatchingPlacesTest {
    private val garage = place("garage", "Garage", "House › Garage")
    private val garageShelf = place("shelf-1", "Top shelf", "House › Garage › Top shelf")
    private val atticShelf = place("shelf-2", "Top shelf", "House › Attic › Top shelf")
    private val places = listOf(garage, garageShelf, atticShelf)

    @Test
    fun wordsMayComeFromTheNameAndThePathInAnyOrder() {
        assertEquals(listOf(garageShelf), matchingPlaces(places, "shelf garage"))
        assertEquals(listOf(garageShelf, atticShelf), matchingPlaces(places, " TOP "))
    }

    @Test
    fun aBlankSearchKeepsTheTreeAndAnUnknownWordFindsNothing() {
        assertEquals(places, matchingPlaces(places, "  "))
        assertEquals(emptyList<LocationNode>(), matchingPlaces(places, "cellar"))
    }

    private fun place(id: String, name: String, breadcrumb: String) = LocationNode(
        id = id,
        parentId = null,
        name = name,
        kind = LocationKind.Shelf,
        markerStrategy = MarkerStrategy.PrintLabel,
        shortCode = "",
        createdAt = 0,
        breadcrumb = breadcrumb,
        depth = 0,
        directCaptureCount = 0,
    )
}
