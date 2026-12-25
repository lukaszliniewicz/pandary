package io.github.lukaszliniewicz.pandary.ui.screens

import io.github.lukaszliniewicz.pandary.domain.LocationKind
import io.github.lukaszliniewicz.pandary.domain.LocationNode
import io.github.lukaszliniewicz.pandary.domain.MarkerStrategy
import io.github.lukaszliniewicz.pandary.domain.SyncedCatalogueNode
import io.github.lukaszliniewicz.pandary.domain.toCaptureDestinationLocation
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class CaptureDestinationLabelTest {
    @Test
    fun aSyncedContainerShowsItsCodeAndCachedParentPath() {
        val container = requireNotNull(
            SyncedCatalogueNode(
                id = "box-1",
                parentId = "garage",
                kindKey = "box",
                kindLabel = "Box",
                title = "Blue box",
                description = null,
                recordState = "ready",
                version = 2,
                locationBreadcrumb = "House › Garage",
                quantity = null,
                representativeMediaId = null,
                representativeMediaUrl = null,
                localRepresentativePath = null,
                labels = emptyList(),
                tags = emptyList(),
                facts = emptyList(),
                searchTerms = emptyList(),
                updatedAt = 1L,
                archivedAt = null,
                deletedAt = null,
                isContainer = true,
                code = "12",
                hasValidCachedDetail = true,
            ).toCaptureDestinationLocation(),
        )

        assertEquals("Blue box", container.name)
        assertEquals("#12 · House › Garage", pickerDisambiguation(container))
    }

    @Test
    fun aLocalPlaceNeedsNoSecondLine() {
        val local = LocationNode(
            id = "garage",
            parentId = null,
            name = "Garage",
            kind = LocationKind.Garage,
            markerStrategy = MarkerStrategy.MarkLater,
            shortCode = "GAR",
            createdAt = 1L,
            breadcrumb = "Garage",
            depth = 0,
            directCaptureCount = 0,
        )

        assertNull(pickerDisambiguation(local))
    }
}
