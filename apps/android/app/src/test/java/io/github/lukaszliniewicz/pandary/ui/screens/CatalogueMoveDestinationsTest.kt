package io.github.lukaszliniewicz.pandary.ui.screens

import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntrySource
import io.github.lukaszliniewicz.pandary.domain.LabelScanResult
import io.github.lukaszliniewicz.pandary.domain.RecordState
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class CatalogueMoveDestinationsTest {
    @Test
    fun aScannedLabelIsADestinationOnlyWhenTheRecordCanGoThere() {
        val source = entry(id = "lamp", title = "Lamp", parentId = "shelf")
        val box = entry(id = "box", title = "Blue box", isContainer = true, parentId = null)
        val shelf = entry(id = "shelf", title = "Shelf", isContainer = true, parentId = null)
        fun problem(id: String) = moveScanProblem(
            LabelScanResult.Record(nodeId = id, title = "Wrench"),
            source,
            listOf(box, shelf),
        )

        assertNull(problem("box"))
        assertNull(
            moveScanProblem(LabelScanResult.NotOnPhone("No name yet.", "box"), source, listOf(box)),
        )
        assertEquals("It is already there.", problem("shelf"))
        assertEquals("That label is on what you are moving.", problem("lamp"))
        assertEquals("That label is on Wrench, which cannot hold other things.", problem("wrench"))
        assertEquals(
            "No such label.",
            moveScanProblem(LabelScanResult.NotPandary("No such label."), source, listOf(box)),
        )
    }

    @Test
    fun aContainerItemAndABoxCanReceiveRecordsButAPlainItemCannot() {
        val source = entry(id = "source", title = "Cables", parentId = "shelf")
        val box = entry(
            id = "box",
            title = "Blue box",
            kindKey = "box",
            isContainer = true,
            parentId = null,
        )
        val promotedItem = entry(
            id = "promoted-item",
            title = "Toolbag",
            isContainer = true,
            parentId = "shelf",
        )
        val plainItem = entry(id = "plain-item", title = "Another cable", parentId = "shelf")

        val destinations = catalogueMoveDestinations(
            source,
            listOf(box, promotedItem, plainItem),
        )

        assertEquals(listOf("box", "promoted-item"), destinations.map(CatalogueEntry::id))
    }

    @Test
    fun theRecordsOwnDescendantsAreExcludedWhenTheCachedTreeProvesThem() {
        val source = entry(id = "box", title = "Blue box", isContainer = true, parentId = null)
        val childBox = entry(
            id = "inner-box",
            title = "Small box",
            isContainer = true,
            parentId = "box",
        )
        val grandchildBag = entry(
            id = "bag",
            title = "Pouch",
            isContainer = true,
            parentId = "inner-box",
        )
        val unrelated = entry(
            id = "shelf-box",
            title = "Shelf box",
            isContainer = true,
            parentId = "shelf",
        )

        val destinations = catalogueMoveDestinations(
            source,
            listOf(childBox, grandchildBag, unrelated),
        )

        assertEquals(listOf("shelf-box"), destinations.map(CatalogueEntry::id))
    }

    @Test
    fun anArchivedContainerInTheChainCannotHideADeeperDescendant() {
        val source = entry(id = "box", title = "Blue box", isContainer = true, parentId = null)
        val archivedMiddle = entry(
            id = "old-inner",
            title = "Old inner box",
            isContainer = true,
            parentId = "box",
        ).copy(isArchived = true)
        val deep = entry(
            id = "deep-box",
            title = "Deep box",
            isContainer = true,
            parentId = "old-inner",
        )
        val unrelated = entry(
            id = "shelf-box",
            title = "Shelf box",
            isContainer = true,
            parentId = "shelf",
        )

        val destinations = catalogueMoveDestinations(
            source,
            listOf(source, archivedMiddle, deep, unrelated),
        )

        assertEquals(listOf("shelf-box"), destinations.map(CatalogueEntry::id))
    }

    @Test
    fun archivedRemoteOnlyAndLocalDestinationsAreNotOffered() {
        val source = entry(id = "source", title = "Cables", parentId = "shelf")
        val archived = entry(
            id = "archived",
            title = "Archived box",
            isContainer = true,
            parentId = "shelf",
        ).copy(isArchived = true)
        val remoteOnly = entry(
            id = "remote-only",
            title = "Remote box",
            isContainer = true,
            parentId = "shelf",
            isCachedCanonical = false,
        )
        val local = entry(
            id = "local",
            title = "Local box",
            isContainer = true,
            parentId = "shelf",
        ).copy(source = CatalogueEntrySource.Local)

        val destinations = catalogueMoveDestinations(
            source,
            listOf(archived, remoteOnly, local),
        )

        assertEquals(emptyList<String>(), destinations.map(CatalogueEntry::id))
    }

    private fun entry(
        id: String,
        title: String,
        parentId: String?,
        kindKey: String = "item",
        isContainer: Boolean = false,
        isCachedCanonical: Boolean = true,
    ) = CatalogueEntry(
        id = id,
        source = CatalogueEntrySource.Canonical,
        title = title,
        kindKey = kindKey,
        kindLabel = kindKey,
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
        isContainer = isContainer,
        isCachedCanonical = isCachedCanonical,
        parentId = parentId,
    )
}
