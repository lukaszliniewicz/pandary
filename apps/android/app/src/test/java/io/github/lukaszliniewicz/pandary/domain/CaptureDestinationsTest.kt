package io.github.lukaszliniewicz.pandary.domain

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class CaptureDestinationsTest {
    @Test
    fun thePickerListsPromotedContainersAfterLocalPlaces() {
        val localPlace = localPlace("garage", "Garage")
        val box = containerNode(id = "box-1", title = "Blue box", code = "12")
        val promotedBag = containerNode(
            id = "bag-1",
            title = "Toolbag",
            kindKey = "item",
            kindLabel = "Item",
        )

        val destinations = mergeCaptureDestinations(
            listOf(localPlace),
            listOf(box, promotedBag),
        )

        assertEquals(listOf("garage", "box-1", "bag-1"), destinations.map { it.id })
        assertEquals(localPlace, destinations.first())
        val syntheticBox = destinations.single { it.id == "box-1" }
        assertEquals("Blue box", syntheticBox.name)
        assertEquals("12", syntheticBox.shortCode)
        assertEquals("House › Garage › Blue box #12", syntheticBox.breadcrumb)
        assertEquals("House › Garage", syntheticBox.parentBreadcrumb)
        assertEquals("Box", syntheticBox.kindLabel)
        assertEquals(LocationKind.Box, syntheticBox.kind)
        assertTrue(syntheticBox.isSyncedContainer)
        assertTrue(syntheticBox.isStorage)

        val syntheticBag = destinations.single { it.id == "bag-1" }
        assertEquals("Toolbag", syntheticBag.name)
        assertEquals("House › Garage › Toolbag", syntheticBag.breadcrumb)
        assertTrue(syntheticBag.isSyncedContainer)
    }

    @Test
    fun aPlaceThatIsBothALocationRowAndAContainerIsListedOnce() {
        val localPlace = localPlace("box-1", "Blue box")

        val destinations = mergeCaptureDestinations(
            listOf(localPlace),
            listOf(containerNode(id = "box-1", title = "Blue box", code = "12")),
        )

        assertEquals(1, destinations.size)
        assertEquals(localPlace, destinations.single())
        assertFalse(destinations.single().isSyncedContainer)
        assertEquals("Garage › Blue box", destinations.single().breadcrumb)
    }

    @Test
    fun inactiveOrUnusableContainersAreNeverOffered() {
        val destinations = mergeCaptureDestinations(
            listOf(localPlace("garage", "Garage")),
            listOf(
                containerNode(id = "archived", title = "Old box", archived = true),
                containerNode(id = "deleted", title = "Gone box", deleted = true),
                containerNode(id = "plain", title = "Plain cable", isContainer = false),
                containerNode(id = "uncached", title = "Not hydrated", validDetail = false),
            ),
        )

        assertEquals(listOf("garage"), destinations.map { it.id })
    }

    @Test
    fun aContainerKnownOnlyByItsSuggestedNameIsOfferedUnderThatName() {
        val destinations = mergeCaptureDestinations(
            emptyList(),
            listOf(
                containerNode(
                    id = "bag",
                    title = null,
                    suggestedTitle = "Cable zip bag",
                    code = "2",
                    kindKey = "item",
                    kindLabel = "Item",
                ),
                containerNode(id = "nameless", title = null),
            ),
        )

        assertEquals(listOf("bag"), destinations.map { it.id })
        assertEquals("Cable zip bag", destinations.single().name)
        assertEquals("House › Garage › Cable zip bag #2", destinations.single().breadcrumb)
    }

    @Test
    fun aContainerDestinationFinalizesOnItsOwnNodeWithoutALocationDependency() {
        val container = CaptureDestination(
            id = "box-1",
            workspaceId = "workspace-1",
            breadcrumb = "House › Garage › Blue box #12",
            isSyncedContainer = true,
        )

        val plan = captureFinalizationPlan(
            destination = container,
            openLocationDependencyId = "create-location-op",
        )

        assertEquals("box-1", plan.destinationNodeId)
        assertEquals("House › Garage › Blue box #12", plan.destinationBreadcrumb)
        assertNull(plan.locationDependencyId)
    }

    @Test
    fun anExistingLocalPlaceDraftKeepsItsNameAndCreateLocationDependency() {
        val local = CaptureDestination(
            id = "garage",
            workspaceId = "workspace-1",
            breadcrumb = "Garage",
            isSyncedContainer = false,
        )

        val plan = captureFinalizationPlan(local, openLocationDependencyId = "create-location-op")

        assertEquals("garage", plan.destinationNodeId)
        assertEquals("Garage", plan.destinationBreadcrumb)
        assertEquals("create-location-op", plan.locationDependencyId)
    }

    @Test
    fun aDeletedOrArchivedDestinationFailsWithARecoverableMessage() {
        val deleted = captureDestinationFailure(
            destinationExists = false,
            destinationDeleted = false,
            destinationArchived = false,
        )
        val archived = captureDestinationFailure(
            destinationExists = true,
            destinationDeleted = false,
            destinationArchived = true,
        )

        assertEquals(CaptureDestinationFailure.Deleted, deleted)
        assertTrue(requireNotNull(deleted).code.contains("deleted"))
        assertTrue(requireNotNull(deleted).message.contains("stay on this phone"))
        assertEquals(CaptureDestinationFailure.Archived, archived)
        assertTrue(requireNotNull(archived).message.contains("Restore it"))
        assertNull(
            captureDestinationFailure(
                destinationExists = true,
                destinationDeleted = false,
                destinationArchived = false,
            ),
        )
        assertEquals(
            CaptureDestinationFailure.Deleted,
            captureDestinationFailure(
                destinationExists = true,
                destinationDeleted = true,
                destinationArchived = false,
            ),
        )
    }

    @Test
    fun placesFromTheServerStandInTheTreeWithThisPhonesOwn() {
        val garage = containerNode("garage", "Garage").copy(parentId = "house")
        val house = containerNode("house", "House").copy(parentId = null)
        val shelf = containerNode("shelf", "Shelf")
        val loose = containerNode("loose", "Box of a hidden room").copy(parentId = "not-here")
        val archived = containerNode("old", "Old box", archived = true)
        val item = containerNode("drill", "Drill", isContainer = false)
        val bin = localPlace("bin", "Bin").copy(parentId = "garage")

        val tree = placeTree(listOf(bin), listOf(shelf, garage, house, loose, archived, item))

        assertEquals(
            listOf("loose" to 0, "house" to 0, "garage" to 1, "bin" to 2, "shelf" to 2),
            tree.map { it.id to it.depth },
        )
    }

    @Test
    fun placesInsideEachOtherAreShownOnce() {
        val one = containerNode("one", "One").copy(parentId = "two")
        val two = containerNode("two", "Two").copy(parentId = "one")

        assertEquals(
            listOf("one", "two"),
            placeTree(emptyList(), listOf(one, two)).map(LocationNode::id),
        )
    }

    private fun localPlace(id: String, name: String) = LocationNode(
        id = id,
        parentId = null,
        name = name,
        kind = LocationKind.Room,
        markerStrategy = MarkerStrategy.MarkLater,
        shortCode = "LOCAL",
        createdAt = 1L,
        breadcrumb = if (name == "Garage") "Garage" else "Garage › $name",
        depth = if (name == "Garage") 0 else 1,
        directCaptureCount = 0,
    )

    private fun containerNode(
        id: String,
        title: String?,
        suggestedTitle: String? = null,
        code: String? = null,
        kindKey: String = "box",
        kindLabel: String = "Box",
        isContainer: Boolean = true,
        archived: Boolean = false,
        deleted: Boolean = false,
        validDetail: Boolean = true,
    ) = SyncedCatalogueNode(
        id = id,
        parentId = "garage",
        kindKey = kindKey,
        kindLabel = kindLabel,
        title = title,
        description = null,
        recordState = if (archived) "archived" else "ready",
        version = 3,
        locationBreadcrumb = "House › Garage",
        quantity = null,
        representativeMediaId = null,
        representativeMediaUrl = null,
        localRepresentativePath = null,
        labels = emptyList(),
        tags = emptyList(),
        facts = emptyList(),
        searchTerms = emptyList(),
        updatedAt = 200L,
        archivedAt = if (archived) 200L else null,
        deletedAt = if (deleted) 200L else null,
        isContainer = isContainer,
        code = code,
        hasValidCachedDetail = validDetail,
        suggestedTitle = suggestedTitle,
    )
}
